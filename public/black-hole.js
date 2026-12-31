/**
 * CineBeats Gargantua Black Hole WebGL background shader (scroll-reactive).
 * Visually inspired by the user's saved 21st.dev Black Hole bookmark (@vgpu).
 * Exposes window.CineBeatsBlackHole.init(canvas) -> { setScroll(progress) }.
 */
(function () {
  function initBlackHole(canvas) {
    const noop = { setScroll() {} };
    if (!canvas) return noop;

    const reduced =
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const gl =
      canvas.getContext("webgl", { alpha: false, antialias: false, powerPreference: "low-power" }) ||
      canvas.getContext("experimental-webgl");

    if (!gl) {
      document.body.classList.add("bh-fallback");
      return noop;
    }

    const vertSrc = `
      attribute vec2 a_pos;
      void main() {
        gl_Position = vec4(a_pos, 0.0, 1.0);
      }
    `;

    const fragSrc = `
      precision highp float;
      uniform vec2 u_res;
      uniform float u_time;
      uniform vec2 u_mouse;
      uniform float u_scroll;

      float hash(vec2 p) {
        p = fract(p * vec2(123.34, 456.21));
        p += dot(p, p + 45.32);
        return fract(p.x * p.y);
      }

      float noise(vec2 p) {
        vec2 i = floor(p);
        vec2 f = fract(p);
        vec2 u = f * f * (3.0 - 2.0 * f);
        return mix(
          mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
          mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
          u.y
        );
      }

      float fbm(vec2 p) {
        float v = 0.0;
        float a = 0.5;
        mat2 m = mat2(0.8, 0.6, -0.6, 0.8);
        for (int i = 0; i < 4; i++) {
          v += a * noise(p);
          p = m * p * 2.05;
          a *= 0.5;
        }
        return v;
      }

      void main() {
        vec2 uv = (gl_FragCoord.xy - 0.5 * u_res) / min(u_res.x, u_res.y);

        // Scroll pull: hero collapse peaks around scroll 0.0..0.38, then recedes softly
        float collapsePeak = smoothstep(0.0, 0.22, u_scroll) * (1.0 - smoothstep(0.32, 0.72, u_scroll));
        float zoom = 1.0 - 0.16 * collapsePeak + 0.14 * smoothstep(0.42, 1.0, u_scroll);
        uv *= zoom;
        uv.y += mix(0.03, 0.0, smoothstep(0.0, 0.25, u_scroll));
        uv += (u_mouse - 0.5) * vec2(-0.04, 0.025);

        float r = length(uv);
        float angle = atan(uv.y, uv.x);

        // Subtle radial vortex twist as hero content shrinks in
        float vortex = collapsePeak * 0.65 / (0.18 + r * 1.9);
        float swirlAngle = angle + vortex;

        // Deep obsidian space
        vec3 col = vec3(0.02, 0.024, 0.036);

        // Lensed starfield stretched subtly toward the event horizon
        float lensWarp = 1.0 / (1.0 + (0.09 + 0.08 * collapsePeak) / max(r * r, 0.03));
        vec2 starUv = uv * (1.0 + 0.28 * (1.0 - lensWarp));
        vec2 starGrid = floor(starUv * 88.0);
        vec2 starLocal = fract(starUv * 88.0) - 0.5;
        float starRnd = hash(starGrid);
        if (starRnd > 0.991) {
          float d = length(starLocal);
          float twinkle = 0.6 + 0.4 * sin(u_time * (1.5 + fract(starRnd * 37.0) * 2.0) + starRnd * 90.0);
          float star = smoothstep(0.16, 0.0, d) * twinkle;
          col += star * mix(vec3(0.75, 0.86, 1.0), vec3(1.0, 0.92, 0.78), fract(starRnd * 13.0));
        }

        // Accretion disk (faster swirl & brighter photon flare during collapse)
        vec2 diskUv = vec2(uv.x, uv.y * 5.4);
        float diskR = length(diskUv);
        float timeSpin = u_time * 0.28 + u_scroll * 2.6;
        float swirl = fbm(vec2(diskR * 7.5 - timeSpin, swirlAngle * 2.0 + diskR * 4.2));
        float fine = fbm(vec2(diskR * 15.0 - timeSpin * 1.5, swirlAngle * 3.0 - diskR * 6.0));
        float diskBand = exp(-abs(diskUv.y) * 2.55) * smoothstep(0.22, 0.34, diskR) * smoothstep(1.42, 0.46, diskR);
        float diskStreak = mix(0.45, 1.38, swirl) * mix(0.75, 1.25, fine);

        float doppler = mix(0.74, 1.42, smoothstep(0.65, -0.65, uv.x));
        float diskIntensity = diskBand * diskStreak * doppler * (1.0 + 0.42 * collapsePeak);

        // Gravitational lensing arches
        float haloR = abs(r - (0.292 + 0.015 * collapsePeak));
        float haloBand = exp(-haloR * 15.0) * smoothstep(-0.08, 0.26, abs(uv.y) + 0.05);
        float haloNoise = fbm(vec2(swirlAngle * 3.5 + u_time * 0.16 + u_scroll * 1.4, r * 14.0));
        float haloIntensity = haloBand * mix(0.55, 1.35, haloNoise) * (1.0 + 0.35 * collapsePeak);

        // Photon ring flare at event horizon edge
        float photonRing = exp(-abs(r - (0.24 + 0.012 * collapsePeak)) * 52.0) * (0.95 + 0.55 * collapsePeak);

        vec3 goldHot = vec3(1.0, 0.92, 0.74);
        vec3 amberMid = vec3(0.95, 0.58, 0.20);
        vec3 emberOuter = vec3(0.52, 0.17, 0.05);
        vec3 emeraldHint = vec3(0.05, 0.46, 0.27);

        vec3 diskCol = mix(emberOuter, amberMid, clamp(diskIntensity * 1.15, 0.0, 1.0));
        diskCol = mix(diskCol, goldHot, clamp(pow(diskIntensity, 1.55), 0.0, 1.0));

        vec3 haloCol = mix(amberMid * 0.9, goldHot, clamp(haloIntensity * 1.1, 0.0, 1.0));

        col += diskCol * diskIntensity * 1.1;
        col += haloCol * haloIntensity * 0.85;
        col += goldHot * photonRing * 0.72;

        float outerGlow = exp(-abs(r - 0.65) * 3.2) * (0.11 + 0.06 * collapsePeak);
        col += emeraldHint * outerGlow;

        // Slightly dim when user scrolls deep into lower reading sections so cards stay crisp
        float deepDim = mix(1.0, 0.42, smoothstep(0.28, 0.58, u_scroll));
        col *= deepDim;

        // Pitch-black event horizon core
        float horizonEdge = 0.24 + 0.012 * collapsePeak;
        float horizon = smoothstep(horizonEdge, horizonEdge - 0.015, r);
        col = mix(col, vec3(0.008, 0.01, 0.014), horizon);

        float vignette = smoothstep(1.5, 0.35, length(uv * vec2(0.85, 1.05)));
        col *= mix(0.42, 1.0, vignette);

        col = col / (col + vec3(0.86));
        col = pow(max(col, 0.0), vec3(0.92));

        gl_FragColor = vec4(col, 1.0);
      }
    `;

    function compile(type, src) {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
        gl.deleteShader(s);
        return null;
      }
      return s;
    }

    const vs = compile(gl.VERTEX_SHADER, vertSrc);
    const fs = compile(gl.FRAGMENT_SHADER, fragSrc);
    if (!vs || !fs) {
      document.body.classList.add("bh-fallback");
      return noop;
    }

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      document.body.classList.add("bh-fallback");
      return noop;
    }

    gl.useProgram(prog);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]),
      gl.STATIC_DRAW
    );

    const aPos = gl.getAttribLocation(prog, "a_pos");
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

    const uRes = gl.getUniformLocation(prog, "u_res");
    const uTime = gl.getUniformLocation(prog, "u_time");
    const uMouse = gl.getUniformLocation(prog, "u_mouse");
    const uScroll = gl.getUniformLocation(prog, "u_scroll");

    let targetX = 0.5;
    let targetY = 0.5;
    let mouseX = 0.5;
    let mouseY = 0.5;
    let targetScroll = 0;
    let currentScroll = 0;
    const start = performance.now();

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      const w = Math.max(1, Math.floor(window.innerWidth * dpr));
      const h = Math.max(1, Math.floor(window.innerHeight * dpr));
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        gl.viewport(0, 0, w, h);
      }
    }

    function drawFrame(now) {
      mouseX += (targetX - mouseX) * 0.06;
      mouseY += (targetY - mouseY) * 0.06;
      currentScroll += (targetScroll - currentScroll) * (reduced ? 1.0 : 0.14);

      const t = reduced ? 2.4 : (now - start) * 0.001;
      gl.uniform2f(uRes, canvas.width, canvas.height);
      gl.uniform1f(uTime, t);
      gl.uniform2f(uMouse, mouseX, mouseY);
      gl.uniform1f(uScroll, currentScroll);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
    }

    function loop(now) {
      drawFrame(now);
      if (!reduced) requestAnimationFrame(loop);
    }

    window.addEventListener("resize", () => {
      resize();
      if (reduced) drawFrame(performance.now());
    });

    if (!reduced) {
      window.addEventListener(
        "pointermove",
        (e) => {
          targetX = e.clientX / Math.max(1, window.innerWidth);
          targetY = e.clientY / Math.max(1, window.innerHeight);
        },
        { passive: true }
      );
    }

    resize();
    if (reduced) {
      drawFrame(performance.now());
    } else {
      requestAnimationFrame(loop);
    }

    return {
      setScroll(progress) {
        targetScroll = Math.max(0, Math.min(1, Number(progress) || 0));
        if (reduced) drawFrame(performance.now());
      },
    };
  }

  window.CineBeatsBlackHole = { init: initBlackHole };
})();
