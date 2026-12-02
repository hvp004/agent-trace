"""Build small synthetic Claude Code session logs in a temp folder, shaped like the real records."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "plugins", "agent-trace", "scripts"))

T0 = datetime(2026, 12, 1, 7, 0, 0, tzinfo=timezone.utc)


def ts(sec):
    """Timestamp `sec` seconds after T0, in the logs' format (UTC, 3 fractional digits, Z)."""
    return (T0 + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (
        int(round(sec * 1000)) % 1000)


class Log(object):
    """Accumulates records for one log file."""

    def __init__(self):
        self.recs = []
        self._n = 0

    def _id(self, prefix):
        self._n += 1
        return "%s%04d" % (prefix, self._n)

    def prompt(self, sec, text, **extra):
        rec = {"type": "user", "timestamp": ts(sec), "turnOrigin": "human",
               "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        rec.update(extra)
        self.recs.append(rec)

    def request(self, sent, records, model="claude-opus-5-5", usage=None, tools=(), with_ref=True, **extra):
        """One API request: sent at `sent`, streamed back as one record per time in `records`.
        `tools` is a list of (tool_use_id, name, input) put in the last record. Returns the message id."""
        rid = self._id("req-")
        mid = self._id("msg_")
        if with_ref:
            self.recs.append({"type": "api-request", "id": rid, "timestamp": ts(sent)})
        usage = usage or {"input_tokens": 10, "output_tokens": 100, "cache_read_input_tokens": 1000,
                          "cache_creation_input_tokens": 50}
        for i, sec in enumerate(records):
            last = i == len(records) - 1
            content = [{"type": "text", "text": "..."}]
            if last:
                content += [{"type": "tool_use", "id": tid, "name": name, "input": inp or {}}
                            for tid, name, inp in tools]
            rec = {"type": "assistant", "timestamp": ts(sec),
                   "message": {"id": mid, "model": model, "role": "assistant", "content": content,
                               "usage": usage, "stop_reason": "tool_use" if (last and tools) else None}}
            if with_ref:
                rec["requestRef"] = rid
            rec.update(extra)
            self.recs.append(rec)
        return mid

    def result(self, sec, tool_use_id, is_error=False, **extra):
        rec = {"type": "user", "timestamp": ts(sec),
               "message": {"role": "user", "content": [
                   {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": is_error, "content": "x"}]}}
        rec.update(extra)
        self.recs.append(rec)

    def raw(self, rec):
        self.recs.append(rec)

    def write(self, path, bad_line=False):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for r in self.recs:
                f.write(json.dumps(r) + "\n")
            if bad_line:
                f.write("{not json\n")


class Sandbox(object):
    """A fake ~/.claude/projects with one project folder."""

    def __init__(self, project="C--work-demo"):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.project = os.path.join(self.root, project)
        os.makedirs(self.project)

    def session_path(self, sid):
        return os.path.join(self.project, sid + ".jsonl")

    def add_subagent(self, sid, agent_id, meta, log):
        d = os.path.join(self.project, sid, "subagents")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "agent-%s.meta.json" % agent_id), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        log.write(os.path.join(d, "agent-%s.jsonl" % agent_id))

    def close(self):
        self.tmp.cleanup()
