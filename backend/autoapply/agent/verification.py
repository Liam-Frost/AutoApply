"""Keep the live application page with the applicant while verification blocks it."""
import re
import time

from .. import remote
from ..say import say as T


# Match an outage notice, not a job description mentioning maintenance work.
_MAINTENANCE = re.compile(
    r"\b(?:we (?:are|'re)|(?:site|website|system|service|portal|platform) is) (?:currently )?(?:down for|undergoing|under) (?:scheduled |planned |routine |system )?maintenance\b"
    r"|\b(?:down for (?:scheduled )?maintenance|maintenance (?:in progress|en cours)|temporarily unavailable (?:due to|for) (?:scheduled )?maintenance)\b"
    r"|(?:系统|网站|平台|服务)(?:目前|暂时)?(?:正在|正处于)?维护中", re.I)


def maintenance_notice(text):
    return bool(_MAINTENANCE.search(" ".join(str(text or "").split())))


def maintenance_page(page):
    """A short standalone notice can be served with HTTP 200, including after login."""
    try:
        notice = page.evaluate("""() => {
            const text = document.body?.innerText?.trim() || '';
            if (text.length > 1800 || [...document.querySelectorAll('input:not([type=hidden]),textarea,select')]
                .some(e => e.getClientRects().length && !e.disabled)) return '';
            return text;
        }""")
        return isinstance(notice, str) and maintenance_notice(notice)
    except Exception:
        return False  # Navigation can replace the document during a check.


RESTRICTED = (False, False, "restricted")
_RESTRICTION = r"/access is temporarily restricted|temporarily blocked (?:your|this) (?:device|network|access)|accès temporairement restreint|访问暂时受限/i"
_PROBE = r"""([verify,submit,nextStep]) => {
 const visible=e=>{
   const r=e.getBoundingClientRect(), s=getComputedStyle(e);
   return r.width>30 && r.height>20 && s.visibility!=='hidden' && s.display!=='none' && s.opacity!=='0';
 };
 const text=document.body?.innerText||'';
 const code=[...document.querySelectorAll('input')].some(e=>visible(e)&&!e.disabled&&
   (e.autocomplete==='one-time-code'||/verification code|security code|one.time code|验证码|code de vérification/i.test(text)));
 const restricted=RESTRICTION;
 if(restricted.test(text)) return [false,false,'restricted'];
 const prompt=!code && (verify.some(term=>text.includes(term)) || /verify (?:that )?you(?:'re| are) (?:a )?human|confirm you(?:'re| are) human|complete (?:the |this )?(?:captcha|security check|human verification)|i.m not a robot|vérifiez que vous êtes humain/i.test(text));
 const frames=[...document.querySelectorAll('iframe')].filter(e=>{
   const label=[e.title,e.src,e.id,e.name,e.getAttribute('aria-label')].join(' ');
   return visible(e) && !/invisible|badge/i.test(label) && /captcha|turnstile|challenge|human verification/i.test(label)
      && e.getBoundingClientRect().width>=140 && e.getBoundingClientRect().height>=50;
 });
 for(const e of frames){
   if(restricted.test(e.contentDocument?.body?.innerText||'')) return [false,false,'restricted'];
   e.setAttribute('data-aa-verification','');
 }
 // A checked widget stays visible. Observe completion locally without exporting the response.
 const pending=frames.filter(e=>{
   const group=e.closest('.h-captcha,.g-recaptcha,.cf-turnstile')||e.parentElement;
   const field=group?.querySelector('[name="h-captcha-response"],[name="g-recaptcha-response"],[name="cf-turnstile-response"]');
   return !field?.value;
 });
 const frame=pending[0];
 const usable=!![...document.querySelectorAll('input,button,select,textarea,[role=button]')].find(e=>
   visible(e)&&!e.matches(':disabled,[aria-disabled=true]'));
 const next=[...document.querySelectorAll('button,input[type=submit],[role=button]')].find(e=>
   visible(e) && (e.type==='submit'||[submit,nextStep].some(t=>(e.innerText||e.value||'').trim().startsWith(t))||/^(apply|submit|next|continue)/i.test((e.innerText||e.value||'').trim())));
 const enabled=next&&!next.matches(':disabled,[aria-disabled=true]');
 if(frame && next && !enabled) window.__aaWaitingForControl={frame,next};
 const prior=window.__aaWaitingForControl;
 const cleared=!!(frame && enabled && prior?.frame===frame && prior.next===next);
 const receipt=/application received|thank you for applying|application has been submitted|already applied(?!\s*[?？])/i.test(text);
 if(frames.length && !frame && !receipt) return [false,next?!!enabled:usable,'completed'];
 return [!receipt && (prompt||!!(frame&&!cleared)),next?!!enabled:usable,receipt||/unable to apply/i.test(text)];
}""".replace("RESTRICTION", _RESTRICTION)


def probe(page):
    try:
        state = page.evaluate(_PROBE, [[T("server.remote.verifyPrompt"), T("server.remote.verifyPerson")],
                                       T("server.remote.submitLabel"), T("server.remote.nextLabel")])
        if isinstance(state, list) and len(state) == 3:
            # A cross-origin challenge frame can display a refusal instead of a challenge.
            # Only the boolean is returned, never frame content.
            if state[0] and hasattr(page, "verification_restricted") and page.verification_restricted(_RESTRICTION):
                return RESTRICTED
            if state[0] and hasattr(page, "frames"):
                for frame in page.frames:
                    if frame is page.main_frame:
                        continue
                    try:
                        element = frame.frame_element()
                        if (element.get_attribute("data-aa-verification") is not None and element.is_visible()
                                and frame.evaluate(f"() => {_RESTRICTION}.test(document.body?.innerText||'')")):
                            return RESTRICTED
                    except Exception:
                        continue  # Frame navigated while being inspected.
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
    if probe(page) == RESTRICTED:
        if ctx:
            ctx["handoff"] = "restricted"
        page._verification_private = True
        return "restricted"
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
                        if state == RESTRICTED:
                            result = "restricted"
                        elif not state or state[0]:
                            result = "unresolved"
                        elif not pressed and state[2] is not True:
                            result = "recheck" if state[1] else "unresolved"
                    break
            state = probe(page)
            if not pressed and maintenance_page(page):
                result = "maintenance"
                if ctx:
                    ctx.update(network=True, maintenance=True)
                break
            if state == RESTRICTED:
                result = "restricted"
                break
            if owner and owner.exposed and not (state and state[2] == "completed" and state[1]):
                page.wait_for_timeout(300)
                continue
            if state:
                active, usable, terminal = state
                if terminal == "completed":
                    terminal = False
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
        # Returning a usable login form is not evidence that an application went out.
        # Keep receipt checks for post-click handoffs and terminal pages.
        if ctx and (result == "check_result" or (pressed and (not owner or owner.exposed))):
            ctx["exposed"] = True
        page._verification_private = result not in ("recheck","check_result")
        write("verification_handoff", state=result, pressed=pressed)
        if ctx:
            ctx["handoff"] = result
            if result in ("recheck", "check_result"):
                recovery.remember("running")
    return result
