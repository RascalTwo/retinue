// The microphone as 16 kHz 16-bit mono PCM chunks; the browser resamples whatever the mic gives.
export async function record(onChunk: (pcm: ArrayBuffer) => void): Promise<() => Promise<void>> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  const ctx = new AudioContext({ sampleRate: 16000 });
  await ctx.audioWorklet.addModule("/pcm16-worklet.js");
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "pcm16");
  node.port.addEventListener("message", (e: MessageEvent<ArrayBuffer>) => onChunk(e.data));
  node.port.start(); // addEventListener, unlike onmessage, doesn't start the port by itself
  source.connect(node);
  return async () => {
    source.disconnect();
    node.disconnect();
    for (const t of stream.getTracks()) t.stop();
    await ctx.close();
  };
}

export function join(chunks: ArrayBuffer[]): ArrayBuffer {
  const bytes = new Uint8Array(chunks.reduce((n, c) => n + c.byteLength, 0));
  let at = 0;
  for (const c of chunks) {
    bytes.set(new Uint8Array(c), at);
    at += c.byteLength;
  }
  return bytes.buffer;
}
