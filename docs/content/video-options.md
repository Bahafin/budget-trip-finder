# Before/after videos: free options

Written 2026-11-30. "Before" is the flight-only price people quote; "after" is the whole bill for the same trip (flights, hotel, daily spending). This is video #1 in [content-calendar.md](content-calendar.md): "Everyone quotes the flight. Here's the rest of the bill."

## What's built

`video/make_video.py` makes a 14-second vertical MP4 (1080 x 1920, for Shorts, Reels and TikTok) from the engine's own numbers, so a video never shows a figure the site wouldn't. It also writes a caption file with the date, "prices change" and the affiliate line.

```
cd backend
uv run --with pillow --with imageio-ffmpeg --with numpy python ../video/make_video.py CUN --nights 5
```

Output goes to `video/out/` (not committed). Change the destination, nights, adults or tier with the options. Free, no account, no watermark, works offline.

**Not yet in the sample:** voice (the on-screen words are the script, so a voice-over is optional), music, and the real site's look. Check the date and numbers on the day you post.

## Options compared

| Option | Cost | Good for | Catch |
|---|---|---|---|
| **Our script** (Pillow + a bundled ffmpeg) | Free | One video per place, month or budget, made from live data in seconds | Plain look: cards, numbers, count-ups. No voice built in |
| **Remotion** (React video) | Free for individuals and teams of up to 3, including automated renders ([license](https://www.remotion.dev/docs/license/faq)) | Smoother animation, real site components | Heavier setup (Chromium, Node). Its license is due to change in version 5, so re-read it first |
| **Screen recording of the real site** (Playwright records the browser) | Free | Authentic "type $3,000, watch the list" shots | Needs the site to be live and tidy; needs ffmpeg to convert (the bundled one works) |
| **CapCut or Canva free** | Free tiers | One-off edits by hand | Manual every time; templates, music and some effects can be limited or watermarked on free plans (not checked) |

## Voice-over

- **Your own voice** is the safest and the most believable for a small account, and it needs no licence checks.
- **Kokoro** is an offline voice model under Apache 2.0, the clearest licence found for commercial use.
- **Piper:** its licensing is disputed and each voice has its own dataset licence, so check the specific voice before using it on a monetized account.
- **edge-tts:** an unofficial wrapper of Microsoft's online voices; I found nothing confirming monetized use is allowed. Avoid until checked.

Sources: [search results on TTS licences, 2026](https://www.promptquorum.com/power-local-llm/piper-vs-kokoro-tts), [Remotion license FAQ](https://www.remotion.dev/docs/license/faq).

## Rules that apply to every video

- Numbers come from the engine, with the estimate date on screen.
- Affiliate line in the caption ("Links may earn us a commission"); "estimated", never "book with us".
- No auto-posting. A person posts from the brand account and checks the live price first.
