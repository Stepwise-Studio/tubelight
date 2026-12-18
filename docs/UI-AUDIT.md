# Tubelight UI audit · December 2026

Scope covered the local desktop chat, mobile message composition and gestures, and shared input accessibility. This was a targeted audit. The source scan covered 148 TSX files under app, components and ui. It did not render every screen.

| Finding | Change | Regression check |
| --- | --- | --- |
| Failed uploads could disappear when sending the rest of a draft | Keep Send unavailable until each item succeeds or is removed. Retry failed files independently. | Mix a successful file and a failed one. Tap Retry twice. Confirm one retry, both attachments and the original draft. |
| Reply drag kept stretching and could retain the armed flag after cancellation | Bound travel beyond 72 and clear state on finalize | Cancel beyond the threshold, then make a short swipe. Neither should reply. A deliberate 56-point swipe should reply once. |
| Similar filenames lost identifying suffixes | Use single-line middle truncation for native draft and message filenames | Compare two long names with different extensions and listen to the full accessible label. |
| Low emphasis on field labels and hints, four direct inputs without explicit labels | Use the secondary ink token and label browser input, automation instructions and PDF search | Check both themes and navigate with TalkBack. A source scan verifies label props, not spoken output. |
| Desktop draft height was fixed | Grow the composer up to a viewport-relative limit and preserve the send position | Enter multiple lines, paste a long message and switch conversations while a send is pending. |
| Desktop identity and waiting feedback | A fixed blue rim encloses a rotating light layer during pending sends. Keep text feedback and honor reduced motion. | Compare idle, pending and reduced motion. Narrow chat uses the status text while the sidebar is hidden. |

The desktop check used a disposable local database and Chrome at 1080×720 and 360×650. Mobile interaction checks used mocked gesture and upload dependencies. Physical Android rendering, TalkBack, live storage failures and iOS remain device checks. The reference orb is a visual target. The CSS implementation is an original approximation.
