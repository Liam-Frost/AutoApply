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
  closes), not an application confirmation, and the application does not move to "confirmed". The same holds when
  such an email is placed later, by you on the card or when the program places it again at start. In the conversation
  of an earlier round, the third party's email goes to that round, not to a newer one of the same kind.
- When no key places it, the applications' own record does: a "thanks for applying" that came while the program was
  sending one of that employer's applications (the site sends it at the click, minutes before the program records the
  sending) goes to that one - two sent minutes apart are asked; and an email that gives one of the employer's postings'
  titles (what the title has in brackets may be left out) goes to that posting's application. A rejection is not
  placed on an application that had already ended while another one fits.
- An application recorded by hand without a date of sending is a choice for its older emails too, a posting number
  filed with a prefix ("ACME-482913") is found in an email that writes only its digits, and an organisation named in
  brackets in a posting's title counts as its employer.
- Placing an email by hand teaches the application's file: the next email from that sender places itself (while that
  employer has no other application). Taking it off takes that back, and an application whose wait for a third party
  that email had ended waits again.
- A reference number that appears only in the earlier email quoted below a reply no longer counts as the reply's own.
- The "Which application is this email about?" card lists the applications whose files fit first, with why (a second
  line under each choice in the list), and says why the email was not placed by itself.
- AI usage: each AI call of reading email has its own feature under "Email:" - sorting and reading facts, which
  application it is about, reading it with the application's file, suggesting an application, reading dates.
