import * as THREE from 'three';

// Small seeded generator so every load produces the same textures.
function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function finish(canvas, sizeM) {
  const t = new THREE.CanvasTexture(canvas);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  t.generateMipmaps = true;
  t.minFilter = THREE.LinearMipmapLinearFilter;
  t.magFilter = THREE.LinearFilter;
  return { tex: t, sizeM };
}

// Light oak boards running east-west; the canvas covers 2.4 m x 2.4 m.
export function woodTexture() {
  const S = 1024, sizeM = 2.4, c = document.createElement('canvas');
  c.width = c.height = S;
  const g = c.getContext('2d'), r = rng(11), px = S / sizeM;
  const rows = 20, pw = S / rows;
  g.fillStyle = '#d6b280';
  g.fillRect(0, 0, S, S);
  for (let i = 0; i < rows; i++) {
    let x = -r() * 1.2 * px;
    while (x < S) {
      const len = (0.9 + r() * 0.8) * px, tone = 0.92 + r() * 0.14;
      const R = Math.round(214 * tone), G = Math.round(178 * tone), B = Math.round(128 * tone);
      g.fillStyle = `rgb(${R},${G},${B})`;
      g.fillRect(x, i * pw, len + 1, pw);
      for (let k = 0; k < 10; k++) {
        const gy = i * pw + 2 + r() * (pw - 4);
        g.strokeStyle = `rgba(${R - 46},${G - 44},${B - 36},${(0.05 + r() * 0.09).toFixed(3)})`;
        g.lineWidth = 0.6 + r() * 1.1;
        g.beginPath();
        g.moveTo(x, gy);
        g.bezierCurveTo(x + len * 0.33, gy + (r() - 0.5) * 4, x + len * 0.66, gy + (r() - 0.5) * 4, x + len, gy + (r() - 0.5) * 2);
        g.stroke();
      }
      g.fillStyle = 'rgba(74,48,22,0.5)';
      g.fillRect(x + len - 0.5, i * pw, 1.5, pw);
      x += len;
    }
    g.fillStyle = 'rgba(74,48,22,0.42)';
    g.fillRect(0, i * pw, S, 1.3);
  }
  return finish(c, sizeM);
}

// 30 cm light grey tiles; the canvas covers 1.2 m x 1.2 m.
export function tileTexture() {
  const S = 512, sizeM = 1.2, c = document.createElement('canvas');
  c.width = c.height = S;
  const g = c.getContext('2d'), r = rng(23), n = 4, ts = S / n;
  g.fillStyle = '#c9cdd1';
  g.fillRect(0, 0, S, S);
  for (let i = 0; i < n; i++) {
    for (let j = 0; j < n; j++) {
      const v = Math.round(232 * (0.96 + r() * 0.06));
      g.fillStyle = `rgb(${v},${v + 1},${v + 3})`;
      g.fillRect(i * ts + 1.5, j * ts + 1.5, ts - 3, ts - 3);
    }
  }
  return finish(c, sizeM);
}
