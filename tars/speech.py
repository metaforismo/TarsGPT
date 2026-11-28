"""Streaming speech pipeline: TARS starts talking on the first finished sentence.

LLM tokens stream in, get cut at sentence boundaries and queued; a worker
thread synthesizes and plays them one by one while the model is still
generating the rest of the reply.
"""
import logging
import queue
import re
import threading
from . import tts
from .config import Settings

log = logging.getLogger("tars.speech")

# a sentence ends at terminal punctuation FOLLOWED BY whitespace. Not at
# end-of-buffer: a stream can split "3.5" as "3." + "5", and "3." must not
# be spoken early. The final flush speaks whatever is left.
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
MIN_SENTENCE_CHARS = 12  # merge tiny fragments ("Dr.", "No.") into the next one


class Speaker:
    def __init__(self, s: Settings):
        self.s = s
        self.muted = False
        self._q: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._worker, daemon=True, name="tars-speaker").start()

    def say(self, text: str):
        """Queue a complete utterance (used by skills for proactive speech)."""
        text = text.strip()
        if text and not self.muted:
            self._q.put(text)

    def speak_stream(self, chunks) -> str:
        """Consume an iterator of text chunks, speaking sentence by sentence.
        Returns the full assembled text. Every character reaches the
        speaker exactly once: tiny fragments ("No.", "Dr.") are held and
        prefixed to the next sentence instead of being spoken alone."""
        buffer, pending, full = "", "", []
        for chunk in chunks:
            full.append(chunk)
            buffer += chunk
            *complete, buffer = SENTENCE_END.split(buffer)
            for sentence in complete:
                sentence = f"{pending} {sentence.strip()}".strip()
                if len(sentence) < MIN_SENTENCE_CHARS:
                    pending = sentence          # too short alone: carry it
                else:
                    pending = ""
                    self.say(sentence)
        self.say(f"{pending} {buffer.strip()}".strip())
        return "".join(full)

    def wait(self):
        """Block until everything queued has been spoken."""
        self._q.join()

    @property
    def busy(self) -> bool:
        return self._q.unfinished_tasks > 0

    def _worker(self):
        while True:
            text = self._q.get()
            try:
                tts.speak(text, self.s)
            except Exception:
                log.exception("TTS failed for %r", text[:50])
            finally:
                self._q.task_done()
