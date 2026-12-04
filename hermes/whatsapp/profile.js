// POST /comadre-profile {name?, imagePath?}: sets the WhatsApp number's display name and photo through the bridge's own
// socket (a second connection with the same session would kick this one out).
import { readFileSync } from 'fs';
import { jidNormalizedUser } from '@whiskeysockets/baileys';

export function registerProfile(app, { getSock, isConnected }) {
  app.post('/comadre-profile', async (req, res) => {
    const { name, imagePath } = req.body || {};
    if (!isConnected()) return res.status(503).json({ error: 'Not connected to WhatsApp' });
    try {
      const sock = getSock();
      const done = [];
      if (name) {
        await sock.updateProfileName(String(name));
        done.push('name');
      }
      if (imagePath) {
        await sock.updateProfilePicture(jidNormalizedUser(sock.user.id), readFileSync(imagePath));
        done.push('photo');
      }
      res.json({ success: true, done });
    } catch (err) {
      res.status(500).json({ error: err.message });
    }
  });
}
