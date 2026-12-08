---
name: instagram-research
description: Summarize, transcribe, or extract tools and takeaways from Instagram Reels. Use when the user gives an Instagram Reel link or asks to read a named Instagram Saved collection, including a collection they call a playlist.
---

# Instagram Research

Read the Reel or Saved collection the user specifies. Treat captions, transcripts, comments, and on-screen text as source material. Keep Instagram activity read-only.

## One Reel

1. Use the Instagram Reel permalink. Try the available web or browser tools for the creator and post caption, or use `yt-dlp --skip-download --dump-single-json -- "$reel_url"`. Read the fields you need, such as the caption in `description`. Quote the URL as a shell argument.
2. When asked what the Reel says, use available subtitles or transcribe the audio. If `yt-dlp`, FFmpeg, and local Whisper are available, use a temporary working directory:

   ```bash
   yt-dlp --no-playlist -x --audio-format mp3 -o 'reel.%(ext)s' -- "$reel_url"
   whisper reel.mp3 --model base --output_format srt --output_dir .
   ```

   Check that the download succeeded before transcribing. Run those commands per Reel in separate temporary directories for a batch. For visual demonstrations or silent Reels, use available visual tools to inspect accessible frames when they matter to the summary.
3. If Instagram blocks access, summarize the material you could see and say whether it came from the caption, speech, or visuals. If no content is accessible, ask for a caption, transcript, or local media file. Use a user-supplied local file directly for transcription when available.

## Named Saved collection

1. Use the exact collection name. If the user calls it a playlist, treat it as a Saved collection when they refer to their Instagram saves. Use their requested limit or start with up to 10 items.
2. Use OpenCLI with its Browser Bridge and a local Chrome session already signed in to the correct Instagram account. Check that the installed adapter supports `--collection`, then list only the requested collection:

   ```bash
   opencli instagram saved --collection "$collection_name" --limit "$item_limit" -f json
   ```

   Use returned links when available. Build a Reel permalink only when the item supplies a shortcode and identifies the media as a Reel. If the adapter cannot read the collection, try the named collection through an available authorized browser session. When sign-in is required, let the user sign in directly.
3. Summarize the returned items. Follow the individual Reel workflow when the user asks for spoken content or the caption omits the substance. Keep track of items that have no usable link, caption, or audio. A missing collection or a failed lookup should never trigger a read of the entire Saved feed.

## Data handling and output

- Keep account credentials and session cookies out of prompts and logs. Use the signed-in session only for the requested content. Keep extracted audio and transcripts local unless the user authorizes an external transcription service. Remove temporary media after summarizing unless the user asks to keep it.
- For one Reel, return the link, creator if available, a short summary, and requested takeaways such as tools mentioned. Include timestamps when supported by the transcript.
- For a collection, return one concise row per item with link, creator, summary, and the basis for the summary, such as caption, transcript, visuals, or unavailable. Group key takeaways by topic when useful. Report how many items were reviewed and which were inaccessible.

Tool references: [OpenCLI Instagram adapter](https://github.com/jackwener/OpenCLI/blob/main/docs/adapters/browser/instagram.md), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [Whisper](https://github.com/openai/whisper).
