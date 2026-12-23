"""Word Tools plugin: clipboard statistics. Requires the 'clipboard' permission."""
import re


def register(api):
    def _text(api):
        return api.clipboard_read().strip()

    @api.command(r"(?:word count|count words)(?:\s+(?:in|of)\s+(?:the\s+)?(?:clipboard|selection))?", name="word count")
    def word_count(api, ctx):
        text = _text(api)
        if not text:
            return "The clipboard is empty. Copy some text first."
        words = len(re.findall(r"\S+", text))
        sentences = len([s for s in re.split(r"[.!?।]+", text) if s.strip()])
        lines = len(text.splitlines()) or 1
        chars = len(text)
        no_space = len(re.sub(r"\s+", "", text))
        return f"{words} words, {chars} characters ({no_space} without spaces), {sentences} sentences, {lines} lines."

    @api.command(r"(?:character count|count characters)(?:\s+(?:in|of)\s+(?:the\s+)?(?:clipboard|selection))?", name="character count")
    def char_count(api, ctx):
        text = _text(api)
        if not text:
            return "The clipboard is empty. Copy some text first."
        no_space = len(re.sub(r"\s+", "", text))
        return f"{len(text)} characters ({no_space} without spaces)."

    @api.command(r"reading time(?:\s+(?:of|for)\s+(?:the\s+)?(?:clipboard|selection))?", name="reading time")
    def reading_time(api, ctx):
        text = _text(api)
        if not text:
            return "The clipboard is empty. Copy some text first."
        words = len(re.findall(r"\S+", text))
        mins = max(0.1, words / 200.0)
        return f"About {mins:.1f} minute(s) to read ({words} words at 200 words per minute)."
