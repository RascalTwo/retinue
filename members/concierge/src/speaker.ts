// Says each answer in the order it came: Harper's WAV from the PC when it arrives, and the phone's own voice when the PC says it has none or is too slow.
export type Wav = Uint8Array<ArrayBuffer>;
export type Player = {
  wav(data: Wav): Promise<void>;
  phone(text: string): Promise<void>;
  stop(): void;
};

const GIVE_UP_MS = 6000; // the PC's own limit for Harper is 8 s, but a phone shouldn't wait that long in silence

export type Speaker = {
  /** An answer with this id is on its way. */
  expect(id: number, text: string): void;
  /** Harper's voice for answer `id` arrived. */
  audio(id: number, wav: Wav): void;
  /** The PC has no voice for answer `id`: use the phone's. */
  phoneVoice(id: number): void;
  /** Stop at once, and forget what was waiting to be said: they are talking. */
  hush(): void;
};

export function makeSpeaker(
  player: Player,
  onSpeaking: (on: boolean) => void,
  giveUpMs = GIVE_UP_MS,
): Speaker {
  const waiting = new Map<number, (wav: Wav | null) => void>();
  let chain: Promise<void> = Promise.resolve();
  let turn = 0;
  return {
    expect(id, text) {
      const mine = turn;
      const ready = new Promise<Wav | null>((done) => {
        const timer = setTimeout(() => done(null), giveUpMs);
        waiting.set(id, (wav) => {
          clearTimeout(timer);
          done(wav);
        });
      });
      chain = chain.then(async () => {
        const wav = await ready;
        waiting.delete(id);
        if (mine !== turn) return;
        onSpeaking(true);
        try {
          await (wav ? player.wav(wav) : player.phone(text));
        } finally {
          if (mine === turn) onSpeaking(false);
        }
      });
    },
    audio: (id, wav) => waiting.get(id)?.(wav),
    phoneVoice: (id) => waiting.get(id)?.(null),
    hush() {
      turn++;
      for (const resolve of waiting.values()) resolve(null);
      waiting.clear();
      player.stop();
      onSpeaking(false);
    },
  };
}
