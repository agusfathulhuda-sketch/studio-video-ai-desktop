"""Agent-agent pipeline video:

- script_agent : Claude menulis naskah + rencana visual
- voice_agent  : OpenAI TTS membuat voiceover
- timeline     : faster-whisper menyinkronkan kata dengan suara
- renderer     : Remotion + FFmpeg membuat MP4
"""
