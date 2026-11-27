// Renderiza cada cartão de cartoes.html em PNG (30 fps, fundo transparente) e junta num .mov com alfa.
// Uso: node render_cartoes.js <pasta_saida> [cartao...]
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const fs = require('fs'), path = require('path');
(async () => {
  const out = process.argv[2]; const only = process.argv.slice(3);
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 720, height: 1280 } });
  await p.goto('file://' + path.join(__dirname, 'cartoes.html'));
  await p.evaluate(() => document.fonts.ready);
  const list = await p.evaluate(() => window.cardList());
  for (const [k, d] of Object.entries(list)) {
    if (only.length && !only.includes(k)) continue;
    const dir = path.join(out, k); fs.mkdirSync(dir, { recursive: true });
    const n = Math.round(d * 30);
    for (let i = 0; i < n; i++) {
      await p.evaluate(([k, t]) => window.drawCard(k, t), [k, i / 30]);
      await p.screenshot({ path: path.join(dir, `f${String(i).padStart(4, '0')}.png`), omitBackground: true });
    }
    execFileSync('ffmpeg', ['-v', 'error', '-y', '-framerate', '30', '-i', path.join(dir, 'f%04d.png'), '-c:v', 'qtrle', path.join(out, k + '.mov')]);
    fs.rmSync(dir, { recursive: true });
    console.log(k, d + 's');
  }
  await b.close();
})();
