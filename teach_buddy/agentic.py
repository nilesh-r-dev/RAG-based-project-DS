"""Bounded, model-directed retrieval for attached study materials.

The model chooses *what to search and whether to search again*. Python owns
the tools, permitted document scope, budgets, citations and stopping rules.
The model cannot execute arbitrary code, SQL, URLs, or upload/delete data.
"""
from collections import defaultdict
import re
from time import monotonic

from .gemini import AgentFormatError, ProviderError, complete_answer

MAX_ROUNDS = 2
MAX_QUERIES = 5
MAX_REVIEWS = 2
MAX_CONTEXT_CHUNKS = 16
MAX_CONTEXT_CHARS = 40_000
REQUEST_SECONDS = 120

UNVERIFIED = ("I found indexed study material, but couldn't verify a complete answer from it. "
              "Try a more specific topic or attach the relevant source.")
INSUFFICIENT = ("The available study material doesn't contain enough evidence to answer this question reliably. "
                "Try a more specific question or attach another relevant source.")


def supports_agent(provider):
    return all(callable(getattr(provider, name, None)) for name in
               ("agent_plan", "agent_review", "agent_verify"))


def queries_from(values, seen=(), limit=2):
    """Only bounded plain-text search queries, never model-selected tools/scopes."""
    if not isinstance(values, (list, tuple)):
        return []
    used = {" ".join(v.split()).casefold() for v in seen}
    output = []
    for value in values[:12]:
        if not isinstance(value, str):
            continue
        value = " ".join(value.split())[:600].strip()
        key = value.casefold()
        if not key or key in used:
            continue
        used.add(key)
        output.append(value)
        if len(output) >= limit:
            break
    return output


class StudyAgent:
    def __init__(self, provider, db, selected, attached, cite):
        self.provider = provider
        self.db = db
        # Copy and freeze the authenticated chat scope. Model output cannot amend it.
        self.selected = tuple(dict.fromkeys(selected))
        self.attached = {key: attached[key] for key in self.selected}
        self.cite = cite
        self.deadline = monotonic() + REQUEST_SECONDS
        self.searched = []
        self.scores = defaultdict(float)
        self.rows = {}
        self.stats = {"strategy": "agentic-hybrid", "search_rounds": 0, "search_queries": 0,
                      "review_passes": 0, "verification": "not_checked", "outcome": "insufficient"}

    def _check_time(self):
        if monotonic() >= self.deadline - 1:
            raise ProviderError("The study request reached its time limit. Try a narrower question.")

    def _retrieve(self, queries):
        self._check_time()
        # A single batch embedding call per round, even for decomposed queries.
        vectors = self.provider.embed(queries, query=True, deadline=self.deadline)
        if len(vectors) != len(queries):
            raise ProviderError("The study service returned incomplete query vectors.")
        self.stats["search_rounds"] += 1
        for query, vector in zip(queries, vectors):
            self._check_time()
            found = self.db.retrieve(query, vector, list(self.selected), deadline=self.deadline)
            self.searched.append(query)
            self.stats["search_queries"] += 1
            seen = set()
            for rank, row in enumerate(found, 1):
                # The database enforces owner/document scope; this is a second check.
                if not isinstance(row, dict) or row.get("document_id") not in self.attached:
                    continue
                if not isinstance(row.get("text"), str) or not row["text"].strip():
                    continue
                key = (row["document_id"], row.get("id"))
                if row.get("id") is None:
                    key = (row["document_id"], row.get("page"), row.get("start"), row["text"])
                if key in seen:
                    continue
                seen.add(key)
                self.rows[key] = row
                self.scores[key] += 1 / (60 + rank)

    def _evidence(self):
        # Fuse results across subqueries (each individual DB retrieval already
        # fuses semantic and keyword rankings). Avoid duplicate passages.
        keys = sorted(self.rows, key=lambda key: -self.scores[key])
        result, chars, seen_text = [], 0, set()
        for key in keys:
            row = self.rows[key]
            doc = self.attached[row["document_id"]]
            signature = (row["document_id"], row.get("page"), row.get("start"), row["text"])
            if signature in seen_text:
                continue
            if len(result) >= MAX_CONTEXT_CHUNKS:
                break
            if chars + len(row["text"]) > MAX_CONTEXT_CHARS:
                continue
            seen_text.add(signature)
            result.append({"id": len(result)+1, "document_id": row["document_id"],
                           "name": doc["name"], "kind": doc["kind"],
                           "page": row.get("page"), "video_number": row.get("video_number"),
                           "title": row.get("title"), "start": row.get("start"), "end": row.get("end"),
                           "text": row["text"]})
            chars += len(row["text"])
        return result

    def _next_queries(self, values):
        if self.stats["search_rounds"] >= MAX_ROUNDS:
            return []
        remaining = min(2, MAX_QUERIES-len(self.searched))
        return queries_from(values, self.searched, remaining) if remaining > 0 else []

    def _general(self, question, history):
        self._check_time()
        result = self.provider.general_answer(question, history, deadline=self.deadline)
        self.stats["outcome"] = "general"
        self.stats["verification"] = "not_applicable"
        return result, [], self.stats

    def _failure(self, *, had_draft=False):
        self.stats["outcome"] = "unverified" if had_draft else "insufficient"
        return (UNVERIFIED if had_draft else INSUFFICIENT), [], self.stats

    def _recover(self, question, history, *, concept_fallback, corrected_query, had_draft):
        # A failed verification must never turn a rejected draft into a cited answer.
        # A plain concept question in Auto can still receive standalone tutoring.
        if concept_fallback:
            answer, _, stats = self._general(corrected_query or question, history)
            stats["outcome"] = "general_fallback"
            return (answer + "\n\nThis explanation uses general knowledge rather than a confirmed passage from your study material.", [], stats)

        # Strict source requests may expose directly indexed passages, but only
        # when substantive query words actually occur in them. Never reuse a
        # rejected model draft or attach synthetic claims to source IDs.
        terms = set(re.findall(r"[^\W_]{4,}", (corrected_query or question).casefold()))
        terms -= {"what", "which", "explain", "define", "describe", "please", "show", "tell", "about",
                  "from", "with", "this", "that", "these", "those", "here", "video", "lecture", "material",
                  "materials", "notes", "document", "attached", "provided", "topic", "topics", "covered"}
        def stems(words):
            return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in words}
        terms = stems(terms)
        matches = []
        for row in self._evidence():
            tokens = set(re.findall(r"[^\W_]{4,}", row["text"].casefold()))
            score = len(terms & stems(tokens))
            if score:
                matches.append((score, row))
        if matches:
            # Sources are quoted in the expandable references, directly from
            # the authenticated database; the answer carries no invented claims.
            rows = [row for _, row in sorted(matches, key=lambda item: -item[0])[:3]]
            self.stats["outcome"] = "source_excerpts"
            return ("I found indexed passages related to your question. I couldn't confirm a complete explanation, "
                    "but you can read the original text in the references below. "
                    + " ".join(f"[{row['id']}]" for row in rows), rows, self.stats)
        return self._failure(had_draft=had_draft)

    def run(self, question, history, original_query, *, allow_general, concept_fallback=False, corrected_query=""):
        materials = [{"name": doc["name"], "kind": doc["kind"], "pages": doc.get("pages")}
                     for doc in list(self.attached.values())[:100]]
        # Planner sees metadata, not arbitrary database rows. Its decision can
        # narrow the planner-routed general-answer permission, never widen it.
        # Only Python can authorize a standalone Auto concept fallback.
        self._check_time()
        try:
            plan = self.provider.agent_plan(question, history, materials, allow_general, deadline=self.deadline)
        except AgentFormatError:
            plan = {}
        allow_general = bool(allow_general and plan.get("source_required") is False)
        if plan.get("action") == "general" and allow_general:
            return self._general(corrected_query or question, history)
        # Keep the user's original query as a safety net for a poor rewrite.
        # Additional subqueries are chosen by the model, and batch embedded.
        pending = queries_from([original_query, corrected_query, *queries_from(plan.get("queries"), limit=2)], limit=3)
        if not pending:
            pending = [question[:600]]
        feedback, had_draft = "", False

        for _ in range(MAX_REVIEWS):
            if pending:
                self._retrieve(pending)
            evidence = self._evidence()
            can_search = self.stats["search_rounds"] < MAX_ROUNDS and len(self.searched) < MAX_QUERIES
            # On the final pass there is no unbounded search/revision loop.
            another_review = self.stats["review_passes"] + 1 < MAX_REVIEWS
            self._check_time()
            self.stats["review_passes"] += 1
            try:
                decision = self.provider.agent_review(
                    question, history, evidence, list(self.searched), can_search and another_review,
                    allow_general and not had_draft, feedback, deadline=self.deadline)
            except AgentFormatError:
                feedback = "Return a complete, compact response in the required JSON format."
                pending = []
                had_draft = bool(evidence)
                continue

            action = decision.get("action")
            pending = []
            if action == "general" and allow_general and not had_draft:
                return self._general(corrected_query or question, history)
            if action == "search" and another_review:
                pending = self._next_queries(decision.get("queries"))
                if pending:
                    feedback = "Address any missing parts of the original question using the new search observations."
                    continue
            if action == "insufficient":
                if another_review and evidence:
                    feedback = "Answer any directly supported part briefly, rather than refusing the entire question."
                    continue
                return self._recover(question, history, concept_fallback=concept_fallback,
                                     corrected_query=corrected_query, had_draft=had_draft)
            if action != "answer":
                feedback = "Use the available evidence only. If a grounded answer is possible, answer with valid source IDs."
                continue

            had_draft = True
            raw = decision.get("answer")
            answer, sources = "", []
            if isinstance(raw, str) and complete_answer(raw):
                answer, sources = self.cite({**decision, "supported": True}, evidence)
            if not sources:
                feedback = "The draft failed citation or completeness checks. Use only provided IDs and finish the answer."
                continue
            self._check_time()
            try:
                review = self.provider.agent_verify(question, {"answer": answer,
                    "citations": [source["id"] for source in sources],
                    "translations": [{"id": s["id"], "text": s["translated_text"]}
                                     for s in sources if s.get("translated_text")]},
                    sources, list(self.searched), can_search and another_review,
                    deadline=self.deadline)
            except AgentFormatError:
                self.stats["verification"] = "rejected"
                feedback = "The independent check was incomplete. Produce a compact, fully sourced answer."
                continue
            if review.get("action") == "accept":
                self.stats["verification"] = "model_checked"
                self.stats["outcome"] = "grounded"
                return answer, sources, self.stats
            self.stats["verification"] = "rejected"
            if review.get("action") == "insufficient" and not another_review:
                return self._recover(question, history, concept_fallback=concept_fallback,
                                     corrected_query=corrected_query, had_draft=True)
            if review.get("action") == "search" and another_review:
                pending = self._next_queries(review.get("queries"))
            note = review.get("feedback")
            feedback = ("Independent grounding review rejected the draft. Correct unsupported claims and references. "
                        + (note[:600] if isinstance(note, str) else ""))

        return self._recover(question, history, concept_fallback=concept_fallback,
                             corrected_query=corrected_query, had_draft=had_draft or bool(self.rows))
