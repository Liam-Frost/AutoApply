"""Keep the live application page with the applicant while verification blocks it."""
import time

from .. import remote
from ..say import say as T


_PROBE = r"""([verify,submit,nextStep]) => {
 const visible=e=>{
   const r=e.getBoundingClientRect(), s=getComputedStyle(e);
   return r.width>30 && r.height>20 && s.visibility!=='hidden' && s.display!=='none' && s.opacity!=='0';
 };
 const text=document.body?.innerText||'';
 const prompt=verify.some(term=>text.includes(term)) || /verify (?:that )?you(?:'re| are) (?:a )?human|confirm you(?:'re| are) human|complete (?:the |this )?(?:captcha|security check|human verification)|i.m not a robot|vérifiez que vous êtes humain/i.test(text);
 const frame=[...document.querySelectorAll('iframe')].find(e=>{
   const label=e.title+' '+e.src;
   return visible(e) && !/invisible|badge/i.test(label) && /captcha|turnstile|challenge|human verification/i.test(label)
      && e.getBoundingClientRect().width>=140 && e.getBoundingClientRect().height>=50;
 });
 if(frame) frame.setAttribute('data-aa-verification','');
 const usable=!![...document.querySelectorAll('input,button,select,textarea,[role=button]')].find(e=>
   visible(e)&&!e.matches(':disabled,[aria-disabled=true]'));
 const next=[...document.querySelectorAll('button,input[type=submit],[role=button]')].find(e=>
   visible(e) && (e.type==='submit'||[submit,nextStep].some(t=>(e.innerText||e.value||'').trim().startsWith(t))||/^(apply|submit|next|continue)/i.test((e.innerText||e.value||'').trim())));
 const enabled=next&&!next.matches(':disabled,[aria-disabled=true]');
 if(frame && next && !enabled) window.__aaWaitingForControl={frame,next};
 const prior=window.__aaWaitingForControl;
 const cleared=!!(frame && enabled && prior?.frame===frame && prior.next===next);
 const receipt=/application received|thank you for applying|application has been submitted|already applied(?!\s*[?？])/i.test(text);
 return [!receipt && (prompt||!!(frame&&!cleared)),next?!!enabled:usable,receipt||/unable to apply/i.test(text)];
}"""


def probe(page):
    try:
        state = page.evaluate(_PROBE, [[T("server.remote.verifyPrompt"), T("server.remote.verifyPerson")],
                                       T("server.remote.submitLabel"), T("server.remote.nextLabel")])
        if isinstance(state, list) and len(state) == 3:
            return tuple(state)
    except Exception:
        pass
    return None


def handoff(page, write, *, pressed, stalled=False, checkpoint=None, seconds=600):
    """No navigation, new browser or automatic action while the person has control."""
    started = time.monotonic()
    from .. import verification_recovery as recovery
    ctx = recovery.current.get()
    if not recovery.handoff(pressed, stalled):
        page._verification_private = True
        return "unresolved"
    original = page.wait_for_timeout
    page._verification_private = True
    window = remote.attach(page, title=T("server.remote.verifyOnly" if pressed else "server.remote.verifyBefore"),
                           purpose="verification")
    result = "timeout"
    owner = None
    try:
        folder = getattr(getattr(write, "__self__", None), "folder", None)
        if getattr(page.context, "_native_handoff", False) and folder and folder.name.startswith("app_") and folder.name[4:].isdigit():
            from .native_handoff import Owner
            owner = Owner(window, int(folder.name[4:]), time.time() + seconds)
            window.native = True
        write("verification_handoff", state="waiting", pressed=pressed, stalled=stalled)
        if owner:
            owner.observe(page, write, pressed)
        remote.announce(window)
        last_check = started
        clear_since = None
        seen = not stalled
        while time.monotonic() - started < seconds:
            if page.is_closed() or window.closed:
                result = "closed"
                break
            if owner:
                owner.observe(page, write, pressed)
            observation = getattr(getattr(write, "__self__", None), "submission_observation", None)
            if ctx and pressed and observation and not (owner and owner.exposed) and recovery.evidence(dict(
                    writes=observation.writes, click_seen=observation.clicked,
                    dropped=observation.dropped, receipt_seen=observation.receipt_seen,
                    page_reason=observation.reason))[1]:
                result = "rejected"
                break
            now = time.monotonic()
            if checkpoint and now - last_check >= 5:
                if not checkpoint("verification"):
                    result = "ownership_lost"
                    break
                last_check = now
            if owner:
                action = owner.tick(page, write, pressed)
                if action:
                    result = action
                    if action == "check_result":
                        state = probe(page)
                        if not state or state[0]:
                            result = "unresolved"
                    break
                if owner.exposed:
                    page.wait_for_timeout(300)
                    continue
            state = probe(page)
            if state:
                active, usable, terminal = state
                seen |= active
                if terminal and not active:
                    result = "check_result"
                    break
                if seen and not active and (pressed or usable):
                    clear_since = clear_since or now
                    if now - clear_since >= 2:
                        result = "check_result" if pressed else "recheck"
                        break
                else:
                    clear_since = None
            else:
                clear_since = None
            page.wait_for_timeout(300)
    finally:
        page.wait_for_timeout = original
        remote.detach(window)
        if owner:
            try:
                # Drain any activation that occurred during the last page check or timeout.
                if owner.watch:
                    owner.observe(page, write, pressed)
            finally:
                owner.close()
        if ctx and (not owner or owner.exposed):
            ctx["exposed"] = True
        if ctx and result == "recheck" and ctx.get("exposed"):
            result = "check_result"
        page._verification_private = result not in ("recheck","check_result")
        write("verification_handoff", state=result, pressed=pressed)
        if ctx:
            ctx["handoff"] = result
            if result == "recheck":
                recovery.remember("running")
    return result
