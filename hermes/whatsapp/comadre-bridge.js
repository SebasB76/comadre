// Hermes' WhatsApp bridge plus Comadre's POST /comadre-profile (the number's photo and name) and POST /send-url-button
// (a message whose button opens one of Comadre's pages inside WhatsApp, from Vinci's url_button.js). `comadre hermes` copies
// this file and profile.js next to Hermes' bridge.js and points whatsapp.bridge_script here. Each start rebuilds the
// bridge from bridge.js as it is on disk; without its anchor (bridge.js changed shape) it runs bridge.js unchanged.
import { readFileSync, writeFileSync } from 'fs';

const ANCHOR = '\n// Health check\n';
const source = readFileSync(new URL('./bridge.js', import.meta.url), 'utf8');
const firstImport = source.indexOf('\nimport ');

if (source.includes(ANCHOR) && firstImport !== -1) {
  const connected = "isConnected: () => !!sock && connectionState === 'connected'";
  const register = `registerProfile(app, { getSock: () => sock, ${connected} });\n`
    + `registerUrlButton(app, { getSock: () => sock, ${connected}, enqueueSend, trackSentMessageId, messageStore, `
    + 'timeoutMs: SEND_TIMEOUT_MS });\n';
  const patched = `${source.slice(0, firstImport)}\nimport { registerProfile } from './profile.js';\nimport { registerUrlButton } from './url_button.js';`
    + source.slice(firstImport).replace(ANCHOR, `\n${register}${ANCHOR}`)
      // Hermes compares the bridge's reported hash with this launcher's: hashing the generated file would read as stale.
      .replace('readFileSync(fileURLToPath(import.meta.url))', "readFileSync(new URL('./comadre-bridge.js', import.meta.url))");
  const generated = new URL('./bridge.comadre.generated.js', import.meta.url);
  writeFileSync(generated, patched);
  await import(generated.href);
} else {
  console.warn('[comadre] bridge.js has no anchor for /comadre-profile: running it unchanged');
  await import(new URL('./bridge.js', import.meta.url).href);
}
