---
id: 2026-12-07-mail-case-files-af11
type: changed
scope: mail
summary:
  en: "Mail from a background-check or testing company goes to the application that named it; a hand link teaches it"
  zh: "背景调查、测评等第三方的邮件自动归到提到它的申请；手动归属一次后同一发件人自动归属"
  fr: "Les courriels d’un tiers (vérification, test) vont à la candidature qui l’a nommé ; un rattachement manuel l’apprend"
---

Each application now keeps a case file built from the emails placed on it and from your corrections: the addresses
and organisations that wrote about it, the reference numbers it was given, the third parties its emails name (a
background-check company, a testing centre, a booking service) with what they do, and what it is waiting for.

- An email is read in the same AI call as before, which now also states who wrote it, for whom and which third
  parties it names. It is then placed by the case files: the old matching first, then a key only one application holds
  (a reference number, a conversation, an address of an employer you applied to once), then - when several files fit -
  the small model chooses with a quote from the email that the chosen file must support. When two such keys point at
  different applications (the conversation of one, the posting number of another), you are asked.
- A parent company's testing department writing about its subsidiary's application is placed through the subsidiary's
  case file (its emails name the parent as a third party), no longer through a fixed list of one company pair.
- After it is placed, an email from a third party the application's file names is read again for that application:
  "We received your application" from the background-check company is the applicant's part of the check received (an
  event of its background-check round, which is marked done and waiting for its result; the card that asked for it
  closes), not an application confirmation, and the application does not move to "confirmed".
- Placing an email by hand teaches the application's file: the next email from that sender places itself (while that
  employer has no other application). Taking it off takes that back.
- The "Which application is this email about?" card lists the applications whose files fit first, with why (a second
  line under each choice in the list), and says why the email was not placed by itself.
- AI usage: each AI call of reading email has its own feature under "Email:" - sorting and reading facts, which
  application it is about, reading it with the application's file, suggesting an application, reading dates.
