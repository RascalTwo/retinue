// Apple Vision OCR for the frames stage (steno/embed.py): prints {"<path>": "<text>"} for each image argument.
// Accurate, no language correction: identifiers and error strings, not prose (P2 OCR bakeoff: 31/32).
import AppKit
import Foundation
import Vision

var out: [String: String] = [:]
for path in CommandLine.arguments.dropFirst() {
    guard let img = NSImage(contentsOfFile: path),
          let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { continue }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = false
    try? VNImageRequestHandler(cgImage: cg).perform([req])
    out[path] = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
}
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
