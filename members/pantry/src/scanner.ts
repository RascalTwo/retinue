// Barcode reading: the phone's own BarcodeDetector (Android Chrome), else the zxing-wasm ponyfill, served from
// pantry itself rather than a CDN. Only product barcodes: a QR link on the pack is never what's meant.
import type { BarcodeDetector as Detector } from "barcode-detector/ponyfill";
import wasm from "zxing-wasm/reader/zxing_reader.wasm?url";

export type { Detector };
const FORMATS = ["ean_13", "ean_8", "upc_a", "upc_e"] as const;

export async function detector(): Promise<Detector> {
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion -- the platform class and the ponyfill implement one spec
  const native = (globalThis as { BarcodeDetector?: typeof Detector }).BarcodeDetector;
  if (native) {
    const supported = await native.getSupportedFormats();
    const formats = FORMATS.filter((f) => supported.includes(f));
    if (formats.length > 0) return new native({ formats });
  }
  const { BarcodeDetector, prepareZXingModule } = await import("barcode-detector/ponyfill");
  prepareZXingModule({
    overrides: {
      locateFile: (path: string, prefix: string) => (path.endsWith(".wasm") ? wasm : prefix + path),
    },
  });
  return new BarcodeDetector({ formats: [...FORMATS] });
}
