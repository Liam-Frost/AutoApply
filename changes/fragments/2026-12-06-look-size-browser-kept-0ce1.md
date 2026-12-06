---
id: 2026-12-06-look-size-browser-kept-0ce1
type: fixed
scope: applications
summary:
  en: "A run no longer ends on a page picture that is too large, and a cut-off run keeps the browser that worked"
  zh: "页面截图过大时运行不再中断；被打断的运行也会记住能用的那个浏览器"
  fr: "Une exécution ne s’arrête plus sur une capture trop lourde, et une exécution interrompue garde le navigateur qui marchait"
---

A picture of the page is made small before it is sent to the model (a window as large as the screen on a page with a photograph gave more than a megabyte, and the run ended with a buffer error). After the agent moves a site to the other browser, the site stays there even if that run is cut off; before, the next run began in the refused browser again.
