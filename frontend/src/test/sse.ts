// Streaming SSE test helper for MSW. Tests push real SSE frames through fetch() + ReadableStream.
import { HttpResponse } from "msw";

const encoder = new TextEncoder();

export class FakeSse {
  static instances: FakeSse[] = [];

  /** The newest opened SSE stream. */
  static get last(): FakeSse {
    const stream = FakeSse.instances.at(-1);
    if (!stream) throw new Error("No SSE stream");
    return stream;
  }

  /** Close all open streams and reset the list between tests. */
  static reset(): void {
    for (const stream of FakeSse.instances) {
      stream.closeQuietly();
    }
    FakeSse.instances = [];
  }

  /** Create a streaming text/event-stream HttpResponse for an MSW request. */
  static handle(request: Request): HttpResponse<ReadableStream<Uint8Array>> {
    const parsed = new URL(request.url);
    const stream = new FakeSse(parsed.pathname + parsed.search, request.signal);
    return new HttpResponse(stream.body, {
      headers: { "Content-Type": "text/event-stream" },
    });
  }

  readonly url: string;
  closed = false;
  readonly body: ReadableStream<Uint8Array>;
  private controller!: ReadableStreamDefaultController<Uint8Array>;

  private constructor(url: string, signal: AbortSignal) {
    this.url = url;
    this.body = new ReadableStream<Uint8Array>({
      start: (controller) => {
        this.controller = controller;
        // Flush headers immediately so fetch() resolves onOpen.
        controller.enqueue(encoder.encode(": open\n\n"));
      },
      cancel: () => {
        this.closed = true;
      },
    });
    signal.addEventListener("abort", () => {
      this.closed = true;
      this.closeQuietly();
    });
    FakeSse.instances.push(this);
  }

  /** Send a JSON-encoded SSE event through the real stream parser. */
  emit(type: string, data?: unknown): void {
    if (this.closed) return;
    const payload = JSON.stringify(data ?? null);
    const frame = type === "message" ? `data: ${payload}\n\n` : `event: ${type}\ndata: ${payload}\n\n`;
    this.controller.enqueue(encoder.encode(frame));
  }

  /** End the stream from the server side (simulates connection drop / WT restart). */
  disconnect(): void {
    this.closed = true;
    this.closeQuietly();
  }

  private closeQuietly(): void {
    try {
      this.controller.close();
    } catch {
      // Already closed.
    }
  }
}
