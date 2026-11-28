"""LLM brain: streaming OpenAI chat with the TARS persona, hybrid memory and
the skills registry exposed as tools.

chat_stream() yields text chunks as they are generated, so the speech
pipeline can start talking on the first sentence; tool calls (movement,
timers, vision, ...) are accumulated from the stream and executed between
generation rounds.
"""
import json
import logging
from . import skills
from .config import Settings
from .memory import Memory
from .personality import system_prompt

log = logging.getLogger("tars.llm")

MAX_TOOL_ROUNDS = 5


class Brain:
    def __init__(self, s: Settings, memory: Memory, ctx: skills.SkillContext):
        self.s = s
        self.memory = memory
        self.ctx = ctx
        self._client = None
        # some local servers reject the tools parameter; detected at runtime
        self._tools_supported = True

    @property
    def configured(self) -> bool:
        """True with an OpenAI key OR any OpenAI-compatible local server
        (Ollama, LM Studio, llama.cpp, vLLM) via TARS_LLM_BASE_URL."""
        return bool(self.s.openai_api_key or self.s.llm_base_url)

    @property
    def client(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(api_key=self.s.openai_api_key or "local",
                                  base_url=self.s.llm_base_url or None)
        return self._client

    def chat(self, user_text: str, speaker: str | None = None) -> str:
        return "".join(self.chat_stream(user_text, speaker=speaker))

    def chat_stream(self, user_text: str, speaker: str | None = None):
        """Yield reply text chunks; runs skill calls transparently in between.
        speaker: optional identified speaker name (prefixed into the context)."""
        if not self.configured:
            yield ("My cognitive core is offline: set OPENAI_API_KEY or "
                   "TARS_LLM_BASE_URL for a local model.")
            return

        messages = [{"role": "system", "content": system_prompt(self.s)}]
        kg = self.ctx.extras.get("knowledge")
        if kg is not None:
            facts = kg.search(user_text)
            if facts:
                messages.append({"role": "system",
                                 "content": "Known facts possibly relevant now:\n"
                                            + kg.render(facts)})
        messages += self.memory.context_messages(query=user_text)
        user_content = f"[{speaker} is speaking] {user_text}" if speaker else user_text
        messages.append({"role": "user", "content": user_content})
        self.memory.add_turn("user", user_content)

        reply_parts = []
        try:
            for _ in range(MAX_TOOL_ROUNDS):
                content, tool_calls = yield from self._stream_round(messages, reply_parts)
                if not tool_calls:
                    break
                messages.append({"role": "assistant", "content": content or None,
                                 "tool_calls": tool_calls})
                for tc in tool_calls:
                    messages.append({"role": "tool", "tool_call_id": tc["id"],
                                     "content": self._run_tool_call(tc)})
            else:
                # every round asked for more tools: give the model one last
                # turn WITHOUT tools so it must answer with the results it
                # already has, instead of the reply silently coming back empty
                log.warning("tool round limit reached, forcing a final answer")
                yield from self._stream_round(messages, reply_parts, use_tools=False)
        except Exception as e:
            log.exception("LLM stream failed")
            yield f"Cognitive fault: {e}"
        finally:
            reply = "".join(reply_parts).strip()
            if reply:
                self.memory.add_turn("assistant", reply)

    def _run_tool_call(self, tc: dict) -> str:
        """Execute one requested tool. Malformed arguments become an error
        result the model can read and retry - one bad call must not abort
        the whole reply."""
        name = tc["function"]["name"]
        try:
            args = json.loads(tc["function"]["arguments"] or "{}")
        except ValueError as e:
            return f"error: arguments for {name} were not valid JSON ({e}); retry"
        if not isinstance(args, dict):
            return f"error: arguments for {name} must be a JSON object; retry"
        log.info("skill call: %s(%s)", name, args)
        return skills.run(name, args, self.ctx)

    def _create_stream(self, messages: list, use_tools: bool = True):
        kwargs = dict(model=self.s.openai_model, messages=messages,
                      max_tokens=500, stream=True)
        if self._tools_supported and use_tools:
            kwargs["tools"] = skills.tool_schemas()
        try:
            return self.client.chat.completions.create(**kwargs)
        except Exception as e:
            # local servers (older Ollama, llama.cpp) may reject `tools`;
            # degrade to plain chat instead of failing the conversation
            if self._tools_supported and any(w in str(e).lower()
                                             for w in ("tool", "function")):
                log.warning("LLM server rejected tools, continuing without "
                            "skills: %s", e)
                self._tools_supported = False
                kwargs.pop("tools", None)
                return self.client.chat.completions.create(**kwargs)
            raise

    def _stream_round(self, messages: list, reply_parts: list,
                      use_tools: bool = True):
        """One streamed completion. Yields content chunks; returns
        (content, tool_calls) where tool_calls is in API message format."""
        stream = self._create_stream(messages, use_tools)

        content = ""
        calls: dict[int, dict] = {}
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                content += delta.content
                reply_parts.append(delta.content)
                yield delta.content
            for tc in delta.tool_calls or []:
                slot = calls.setdefault(tc.index, {
                    "id": "", "type": "function",
                    "function": {"name": "", "arguments": ""}})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function and tc.function.name:
                    slot["function"]["name"] += tc.function.name
                if tc.function and tc.function.arguments:
                    slot["function"]["arguments"] += tc.function.arguments
        return content, [calls[i] for i in sorted(calls)]
