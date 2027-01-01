# PILATUS local fal adapter — ClipMaker 0.8.68
PILATUS adaptation of the MIT-licensed ClipMaker. Original upstream and Kie provider unchanged. HappyWan Standard/Prime reference-to-video; image and audio references, no input video or paid images in v1.

Set video.provider = fal, video.model = happywan/video, video.resolution = 720p, video.aspect_ratio = 9:16. For each scene use duration, motion, video_refs (paths in project), audio_refs (local trimmed WAV/MP3). Reference images/audio incur no extra generation charge. Set each duration to exact whole seconds; approved master replaces generated audio during assembly. Flow/Vids remain manual and free when quota allows.

Credentials: FAL_KEY (API), optionally FAL_BILLING_KEY (billing-reading key from same account) in environment or %LOCALAPPDATA%/ClipMaker/fal.env. Keep outside repository, never in chat. No key → paid launch blocked. Account balance and quote must be verifiable; missing permissions/unsupported pricing → block. The studio shows last verified balance and quote in the existing budget bar. 

Use this checkout's .venv/Scripts/python.exe (or your own Python 3.11+) with scripts/fal_provider.py:
* balance — refresh verified account balance, no generation.
* plan --project path --only S01,S02 — public planning estimate; --live requests current account price and actual balance; no generation. Same live preflight: gate_preflight.py --project path --provider fal --only S01,S02.
* After actual owner approves exact scenes, refs, prompt, total and maximum: approve --project path --only S01,S02 --quote FINGERPRINT --max-usd X --approval-note 'actual owner approval'. This does not launch.
* shoot --project path --only S01,S02, or node pipeline/video.js project.json --provider fal --only S01,S02. Requires fresh native script/prompts gates, a fresh single-use matching approval, live exact quote and balance. No input upload before the gate. No automatic client retries. Keep generated file and request ID in existing project clips; review via unchanged guardian/editor. If request times out, recover --project path --only S01. Never regenerate uncertain requests. Retakes get new scene ID and approval.
* Cost ledger clips/fal-ledger.jsonl records reservations, request IDs and measured before/after account balance. Account delta is not claimed as item-specific charge.

Price & billing: https://fal.ai/docs/platform-apis/v1/account/billing ; https://fal.ai/docs/platform-apis/v1/models/pricing/estimate ; https://fal.ai/models/alibaba/happy-wan/reference-to-video/api . Estimates are advisory; re-price before launch, public discount until 2027-01-14 00:00 UTC. No purchase or top-up in this adapter.

