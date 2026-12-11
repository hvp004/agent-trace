"""--export otlp: the session as one OpenTelemetry OTLP/JSON file (same as --otlp)."""
from . import Exporter, register


@register
class OtlpJson(Exporter):
    name = "otlp"
    description = "OpenTelemetry OTLP/JSON trace file (GenAI semantic conventions)"
    extension = ".otlp.json"

    def export(self, ctx, path):
        import otlp
        req = otlp.build_request(ctx.root, ctx.prices)
        n = len(req["resourceSpans"][0]["scopeSpans"][0]["spans"])
        return "OTLP trace (%d spans, trace id %s): %s" % (n, otlp.trace_id(ctx.session_id), otlp.write_file(req, path))
