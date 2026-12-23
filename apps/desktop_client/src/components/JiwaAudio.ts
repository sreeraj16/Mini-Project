/** Lightweight Web Audio synthesizer for Jiwa's soft chimes (no external audio files). */

let _ctx: AudioContext | null = null;

function getCtx(): AudioContext | null {
  try {
    const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
    if (!AudioCtx) return null;
    if (!_ctx) _ctx = new AudioCtx();
    if (_ctx.state === "suspended") {
      void _ctx.resume().catch(() => {});
    }
    return _ctx;
  } catch {
    return null;
  }
}

export function playChime(kind: "wake" | "start" | "stop" | "done"): void {
  const ctx = getCtx();
  if (!ctx) return;
  try {
    const now = ctx.currentTime;
    const playTone = (freq: number, start: number, dur: number, peak = 0.06) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, start);
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(peak, start + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + dur + 0.02);
    };

    if (kind === "wake") {
      playTone(587.33, now, 0.14, 0.065);
      playTone(880, now + 0.09, 0.22, 0.07);
    } else if (kind === "start") {
      playTone(659.25, now, 0.12, 0.055);
    } else if (kind === "stop") {
      playTone(523.25, now, 0.12, 0.045);
      playTone(392.0, now + 0.08, 0.16, 0.045);
    } else {
      playTone(523.25, now, 0.12, 0.05);
      playTone(783.99, now + 0.07, 0.18, 0.055);
    }
  } catch {
    /* ignore audio errors */
  }
}
