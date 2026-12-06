---
id: 2026-12-06-browser-memory-framed-upload-c8f2
type: fixed
scope: applications
summary:
  en: "A site that refuses the automated browser stays in the ordinary one; files upload into embedded forms there"
  zh: "拒绝自动浏览器的网站之后一直用普通浏览器；普通浏览器里也能给内嵌表单上传文件"
  fr: "Un site qui refuse le navigateur automatisé reste dans le navigateur ordinaire ; l’envoi de fichiers y marche dans les formulaires intégrés"
---

Two causes of applications that used up their budget without being sent. (1) Every run saves the site's cookies, so the first run in the automated browser marked the site as signed in there, and that mark outranked the rule written when the site refused that browser: each later run began in the refused browser again, the send was never tried in the one that worked, and what was signed in to there was not kept. A rule for the site now comes first, and moving a site also moves its sign-in. (2) In the ordinary browser a file field inside a frame of the same site (an embedded application form) was listed but the upload timed out waiting for it; it is now reached like every other control.
