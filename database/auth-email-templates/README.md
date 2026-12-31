# Teach Buddy Chat email templates

Configure the confirmation and recovery templates in the Teach Buddy Chat Supabase project under Authentication > Emails. Use the production Site URL and an exact redirect allowlist entry. Copy the HTML from each matching file.

| Template | Subject |
|---|---|
| Confirm sign up | Confirm your email — Teach Buddy Chat |
| Reset password | Reset your password — Teach Buddy Chat |

The links carry a single-use Supabase token hash in the browser fragment, not in the hosting server URL. The frontend removes the fragment and shows an explicit verification button; users can alternatively enter their emailed OTP. Deploy the matching frontend before using these templates. Keep email confirmation enabled.

Set a verified sender name of Teach Buddy Chat in custom SMTP. Supabase built-in email is rate-limited and its sender cannot be branded. Never commit SMTP credentials. Disable click tracking for auth messages.
