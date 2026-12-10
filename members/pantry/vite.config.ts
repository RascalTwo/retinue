import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  ssr: { noExternal: true }, // the server ships as one file, with no node_modules on the NAS
  test: { include: ["server/**/*.test.ts", "src/**/*.test.ts"] },
});
