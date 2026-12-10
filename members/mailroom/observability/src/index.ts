/**
 * Traces to Phoenix, which is the review surface — see `docs/adr/0002-phoenix-over-a-bespoke-review-ui.md`.
 *
 * This is not general-purpose observability. It exists so a human can read what the model was
 * given, what it answered, and say "that was wrong" — so the shape that matters is OpenInference's
 * LLM span, which is what makes Phoenix show a span as a model call with an annotation control
 * rather than as an anonymous bar on a timeline.
 *
 * Deliberately no auto-instrumentation. The OpenTelemetry auto-instrumentations patch runtime
 * internals and are the part with a shaky record under Bun; hand-written spans are both the thing
 * we actually want and the thing that does not depend on any of that. Verified 2026-08-08 on Bun
 * 1.3.11: spans reach Phoenix and come back out of its API with `span_kind: LLM`.
 */
import type { Span, Tracer } from "@opentelemetry/api";
import { context, SpanStatusCode, trace } from "@opentelemetry/api";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { BasicTracerProvider, BatchSpanProcessor } from "@opentelemetry/sdk-trace-base";
import { ATTR_SERVICE_NAME } from "@opentelemetry/semantic-conventions";

/**
 * Phoenix speaks OTLP over protobuf and rejects JSON outright with a 415.
 *
 * This is worth stating because the JSON exporter is the more obvious package to reach for, it
 * installs and runs without complaint, and the failure arrives as an export error well after
 * startup rather than as anything that looks like misconfiguration.
 */
export interface TracingOptions {
  /** Names the service in Phoenix, so `steward` and `herald` stay apart in one project. */
  serviceName: string;
  /** Phoenix's OTLP/HTTP collector, e.g. `http://localhost:6784/v1/traces`. */
  endpoint: string;
  /** Phoenix groups traces by project. Keeps real decisions out of whatever `default` accumulates. */
  projectName: string;
}

export interface Tracing {
  tracer: Tracer;
  /** Flushes pending spans. A batched exporter otherwise drops whatever has not been sent. */
  shutdown(): Promise<void>;
}

/** Tracing that goes nowhere, for tests and for when Phoenix is not configured. */
export function noopTracing(): Tracing {
  return {
    tracer: trace.getTracer("noop"),
    shutdown: (): Promise<void> => Promise.resolve(),
  };
}

export function startTracing(options: TracingOptions): Tracing {
  const provider = new BasicTracerProvider({
    resource: resourceFromAttributes({
      [ATTR_SERVICE_NAME]: options.serviceName,
      // Phoenix reads its project from the resource; without it everything lands in `default`.
      "openinference.project.name": options.projectName,
    }),
    spanProcessors: [new BatchSpanProcessor(new OTLPTraceExporter({ url: options.endpoint }))],
  });

  return {
    tracer: provider.getTracer(options.serviceName),
    shutdown: async (): Promise<void> => {
      await provider.forceFlush();
      await provider.shutdown();
    },
  };
}

/** The OpenInference attributes that make Phoenix treat a span as a reviewable model call. */
export interface LlmSpanFields {
  model: string;
  /** What the model was given. Shown as the span's input, and what a reviewer judges against. */
  input: string;
  /** What the model answered. JSON is fine — Phoenix renders it. */
  output: string;
}

/**
 * Runs `work` inside an LLM span.
 *
 * The span is ended on both paths, and a throw is recorded rather than swallowed: a classification
 * that failed is itself a thing worth seeing in the review surface, and a span that never ends is
 * worse than no span because Phoenix shows it as permanently running.
 *
 * `parent` nests it under another span. Passed rather than read from the active context because
 * no context manager is registered (see the note on auto-instrumentation above), so there is no
 * active context to read.
 */
export async function llmSpan<T>(
  tracer: Tracer,
  name: string,
  model: string,
  input: string,
  work: (span: Span) => Promise<T>,
  describe: (result: T) => string,
  parent?: Span,
): Promise<T> {
  const span = tracer.startSpan(
    name,
    {},
    parent === undefined ? undefined : trace.setSpan(context.active(), parent),
  );
  span.setAttributes({
    "openinference.span.kind": "LLM",
    "llm.model_name": model,
    "input.value": input,
  });
  try {
    const result = await work(span);
    span.setAttribute("output.value", describe(result));
    span.setStatus({ code: SpanStatusCode.OK });
    return result;
  } catch (error) {
    span.setStatus({ code: SpanStatusCode.ERROR, message: (error as Error).message });
    throw error;
  } finally {
    span.end();
  }
}
