/**
 * CineBeats Ambient Cue Synthesizer (Web Audio API).
 * Provides instant, dependency-free ambient sound previews for the scattered
 * hero soundtrack cards (labeled clearly as ambient Web Audio previews alongside
 * direct links to the official tracks on Spotify).
 */
(function () {
  const CUES = [
    {
      id: "cornfield-chase",
      title: "Cornfield Chase",
      movie: "Interstellar",
      composer: "Hans Zimmer",
      durationSec: 28,
      displayDuration: "2:06",
      accent: "linear-gradient(135deg,#f5a64a,#fde68a)",
      spotifyUrl: "https://open.spotify.com/search/Cornfield%20Chase%20Interstellar%20Hans%20Zimmer",
      tempoMs: 240,
      padFreqs: [110, 164.81, 220],
      arpFreqs: [440, 523.25, 659.25, 523.25, 440, 523.25, 659.25, 783.99],
      wave: "triangle",
    },
    {
      id: "no-time-for-caution",
      title: "No Time for Caution",
      movie: "Interstellar",
      composer: "Hans Zimmer",
      durationSec: 28,
      displayDuration: "4:06",
      accent: "linear-gradient(135deg,#1db954,#86efac)",
      spotifyUrl: "https://open.spotify.com/search/No%20Time%20for%20Caution%20Interstellar",
      tempoMs: 280,
      padFreqs: [98, 146.83, 196, 233.08],
      arpFreqs: [196, 293.66, 392, 466.16, 392, 293.66, 349.23, 440],
      wave: "sawtooth",
    },
    {
      id: "time",
      title: "Time",
      movie: "Inception",
      composer: "Hans Zimmer",
      durationSec: 32,
      displayDuration: "4:35",
      accent: "linear-gradient(135deg,#38bdf8,#a5f3fc)",
      spotifyUrl: "https://open.spotify.com/search/Time%20Inception%20Hans%20Zimmer",
      tempoMs: 680,
      padFreqs: [110, 164.81, 196, 261.63],
      arpFreqs: [220, 261.63, 329.63, 392, 293.66, 349.23, 440, 329.63],
      wave: "sine",
    },
    {
      id: "pauls-dream",
      title: "Paul's Dream",
      movie: "Dune",
      composer: "Hans Zimmer",
      durationSec: 30,
      displayDuration: "7:03",
      accent: "linear-gradient(135deg,#e2e8f0,#f9d8a7)",
      spotifyUrl: "https://open.spotify.com/search/Pauls%20Dream%20Dune%20Hans%20Zimmer",
      tempoMs: 520,
      padFreqs: [73.42, 110, 146.83],
      arpFreqs: [146.83, 155.56, 220, 293.66, 233.08, 220, 155.56, 146.83],
      wave: "triangle",
    },
  ];

  let ctx = null;
  let master = null;
  let activeNodes = [];
  let arpTimer = null;
  let progTimer = null;
  let currentId = null;
  let isPlaying = false;
  let muted = false;
  let startedAt = 0;
  let elapsedOffset = 0;
  const listeners = new Set();

  function emit() {
    const cue = CUES.find((c) => c.id === currentId) || null;
    const elapsed = cue
      ? isPlaying
        ? Math.min(cue.durationSec, elapsedOffset + (performance.now() - startedAt) / 1000)
        : elapsedOffset
      : 0;
    const payload = {
      cue,
      isPlaying,
      muted,
      elapsed,
      duration: cue ? cue.durationSec : 0,
      progress: cue ? Math.min(1, elapsed / cue.durationSec) : 0,
    };
    listeners.forEach((fn) => fn(payload));
  }

  function ensureCtx() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!ctx) {
      ctx = new AudioCtx();
      master = ctx.createGain();
      master.gain.value = muted ? 0 : 0.24;
      master.connect(ctx.destination);
    }
    if (ctx.state === "suspended") {
      ctx.resume().catch(() => {});
    }
    return ctx;
  }

  function stopAudioNodes() {
    if (arpTimer) {
      clearInterval(arpTimer);
      arpTimer = null;
    }
    if (progTimer) {
      clearInterval(progTimer);
      progTimer = null;
    }
    activeNodes.forEach((n) => {
      try {
        n.stop();
      } catch {}
      try {
        n.disconnect();
      } catch {}
    });
    activeNodes = [];
  }

  function playCue(id, seekRatio = null) {
    const cue = CUES.find((c) => c.id === id);
    if (!cue) return;

    const ac = ensureCtx();
    if (!ac || !master) return;

    if (currentId === id && isPlaying && seekRatio === null) {
      pause();
      return;
    }

    stopAudioNodes();

    if (seekRatio !== null) {
      elapsedOffset = Math.max(0, Math.min(cue.durationSec - 0.5, seekRatio * cue.durationSec));
    } else if (currentId !== id || elapsedOffset >= cue.durationSec - 0.5) {
      elapsedOffset = 0;
    }

    currentId = id;
    isPlaying = true;
    startedAt = performance.now();

    const filter = ac.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.value = cue.wave === "sawtooth" ? 950 : 1400;
    filter.Q.value = 1.2;
    filter.connect(master);

    // Warm sustained pad
    cue.padFreqs.forEach((freq, idx) => {
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = idx === 0 ? "triangle" : "sine";
      osc.frequency.value = freq;
      osc.detune.value = idx % 2 === 0 ? -4 : 4;
      gain.gain.setValueAtTime(0.001, ac.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.09 / cue.padFreqs.length, ac.currentTime + 1.1);
      osc.connect(gain);
      gain.connect(filter);
      osc.start();
      activeNodes.push(osc);
    });

    // Pulsing cinematic motif
    let step = 0;
    const triggerNote = () => {
      if (!ctx || !isPlaying) return;
      const now = ctx.currentTime;
      const freq = cue.arpFreqs[step % cue.arpFreqs.length];
      step += 1;

      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = cue.wave;
      osc.frequency.value = freq;
      const dur = (cue.tempoMs / 1000) * 1.35;
      g.gain.setValueAtTime(0.001, now);
      g.gain.exponentialRampToValueAtTime(cue.wave === "sawtooth" ? 0.065 : 0.11, now + 0.045);
      g.gain.exponentialRampToValueAtTime(0.0008, now + dur);
      osc.connect(g);
      g.connect(filter);
      osc.start(now);
      osc.stop(now + dur + 0.03);
    };

    triggerNote();
    arpTimer = setInterval(triggerNote, cue.tempoMs);

    progTimer = setInterval(() => {
      const elapsed = elapsedOffset + (performance.now() - startedAt) / 1000;
      if (elapsed >= cue.durationSec) {
        // Auto-advance to next scattered cue!
        const nextIdx = (CUES.findIndex((c) => c.id === currentId) + 1) % CUES.length;
        playCue(CUES[nextIdx].id, 0);
        return;
      }
      emit();
    }, 120);

    emit();
  }

  function pause() {
    if (!isPlaying) return;
    elapsedOffset = elapsedOffset + (performance.now() - startedAt) / 1000;
    isPlaying = false;
    stopAudioNodes();
    emit();
  }

  function stop() {
    isPlaying = false;
    elapsedOffset = 0;
    stopAudioNodes();
    emit();
  }

  function toggleMute() {
    muted = !muted;
    if (master && ctx) {
      master.gain.setTargetAtTime(muted ? 0 : 0.24, ctx.currentTime, 0.05);
    }
    emit();
  }

  function nextCue() {
    const idx = CUES.findIndex((c) => c.id === currentId);
    const next = CUES[(idx + 1) % CUES.length];
    playCue(next.id, 0);
  }

  function prevCue() {
    const idx = CUES.findIndex((c) => c.id === currentId);
    const prev = CUES[(idx - 1 + CUES.length) % CUES.length];
    playCue(prev.id, 0);
  }

  function seek(ratio) {
    if (!currentId) return;
    const clamped = Math.max(0, Math.min(0.99, Number(ratio) || 0));
    if (isPlaying) {
      playCue(currentId, clamped);
    } else {
      const cue = CUES.find((c) => c.id === currentId);
      elapsedOffset = cue ? clamped * cue.durationSec : 0;
      emit();
    }
  }

  function subscribe(fn) {
    listeners.add(fn);
    emit();
    return () => listeners.delete(fn);
  }

  window.CineBeatsAudio = {
    CUES,
    playCue,
    pause,
    stop,
    toggleMute,
    nextCue,
    prevCue,
    seek,
    subscribe,
  };
})();
