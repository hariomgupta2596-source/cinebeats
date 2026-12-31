/**
 * CineBeats Gargantua Black Hole WebGL background shader.
 * Visually inspired by the user's saved 21st.dev Black Hole bookmark (@vgpu).
 * Self-contained WebGL1 GLSL with gravitational lensing, Doppler-beamed accretion disk,
 * subtle twinkling starfield, IntersectionObserver pause, and reduced-motion respect.
 */
(function () {
  function initBlackHole(canvas) {
    if (!canvas) return;
    const reduced =
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const gl =
      canvas.getContext("webgl", { alpha: false, antialias: false, powerPreference: "low-power" }) ||
      canvas.getContext("experimental-webgl");

    if (!gl) {
      canvas.parentElement?.classList.add("bh-fallback");
      return;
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
        // Position the black hole slightly lower behind the hero headline
        uv.y += 0.14;
        uv += (u_mouse - 0.5) * vec2(-0.045, 0.025);

        float r = length(uv);
        float angle = atan(uv.y, uv.x);

        // Background color (deep obsidian space)
        vec3 col = vec3(0.022, 0.028, 0.04);

        // Subtle starfield with gentle gravitational lensing stretch
        float lensWarp = 1.0 / (1.0 + 0.08 / max(r * r, 0.03));
        vec2 starUv = uv * (1.0 + 0.25 * (1.0 - lensWarp));
        vec2 starGrid = floor(starUv * 85.0);
        vec2 starLocal = fract(starUv * 85.0) - 0.5;
        float starRnd = hash(starGrid);
        if (starRnd > 0.992) {
          float d = length(starLocal);
          float twinkle = 0.65 + 0.35 * sin(u_time * (1.4 + fract(starRnd * 37.0) * 2.0) + starRnd * 90.0);
          float star = smoothstep(0.16, 0.0, d) * twinkle;
          col += star * mix(vec3(0.75, 0.86, 1.0), vec3(1.0, 0.92, 0.78), fract(starRnd * 13.0));
        }

        // Accretion disk (horizontal Keplerian plane with swirling noise)
        vec2 diskUv = vec2(uv.x, uv.y * 5.6);
        float diskR = length(diskUv);
        float swirl = fbm(vec2(diskR * 7.5 - u_time * 0.28, angle * 2.0 + diskR * 4.2));
        float fine = fbm(vec2(diskR * 15.0 - u_time * 0.45, angle * 3.0 - diskR * 6.0));
        float diskBand = exp(-abs(diskUv.y) * 2.55) * smoothstep(0.24, 0.34, diskR) * smoothstep(1.38, 0.46, diskR);
        float diskStreak = mix(0.45, 1.35, swirl) * mix(0.75, 1.25, fine);

        // Relativistic Doppler beaming (left side slightly brighter & warmer)
        float doppler = mix(0.72, 1.38, smoothstep(0.65, -0.65, uv.x));
        float diskIntensity = diskBand * diskStreak * doppler;

        // Lensed upper & lower gravitational arches (Gargantua halo)
        float haloR = abs(r - 0.295);
        float haloBand = exp(-haloR * 15.5) * smoothstep(-0.08, 0.26, abs(uv.y) + 0.05);
        float haloNoise = fbm(vec2(angle * 3.5 + u_time * 0.16, r * 14.0));
        float haloIntensity = haloBand * mix(0.55, 1.3, haloNoise) * mix(0.8, 1.25, smoothstep(0.4, -0.4, uv.x));

        // Razor-thin photon ring at event horizon edge
        float photonRing = exp(-abs(r - 0.242) * 56.0) * 0.95;

        // Warm amber/gold/cream palette harmonizing subtly with CineBeats emerald
        vec3 goldHot = vec3(1.0, 0.91, 0.72);
        vec3 amberMid = vec3(0.95, 0.58, 0.20);
        vec3 emberOuter = vec3(0.55, 0.19, 0.06);
        vec3 emeraldHint = vec3(0.06, 0.48, 0.28);

        vec3 diskCol = mix(emberOuter, amberMid, clamp(diskIntensity * 1.15, 0.0, 1.0));
        diskCol = mix(diskCol, goldHot, clamp(pow(diskIntensity, 1.6), 0.0, 1.0));

        vec3 haloCol = mix(amberMid * 0.9, goldHot, clamp(haloIntensity * 1.1, 0.0, 1.0));

        col += diskCol * diskIntensity * 1.15;
        col += haloCol * haloIntensity * 0.85;
        col += goldHot * photonRing * 0.75;

        // Subtle emerald atmospheric tint around outer edges to tie into Spotify identity
        float outerGlow = exp(-abs(r - 0.65) * 3.2) * 0.12;
        col += emeraldHint * outerGlow;

        // Pitch-black event horizon core
        float horizon = smoothstep(0.242, 0.228, r);
        col = mix(col, vec3(0.01, 0.012, 0.016), horizon);

        // Keep text over the top/bottom super legible with soft vignette
        float vignette = smoothstep(1.45, 0.35, length(uv * vec2(0.85, 1.05)));
        col *= mix(0.45, 1.0, vignette);

        // Filmic tone mapping
        col = col / (col + vec3(0.85));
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
      canvas.parentElement?.classList.add("bh-fallback");
      return;
    }

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      canvas.parentElement?.classList.add("bh-fallback");
      return;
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

    let targetX = 0.5;
    let targetY = 0.5;
    let mouseX = 0.5;
    let mouseY = 0.5;
    let visible = true;
    let rafId = null;
    const start = performance.now();

    function resize() {
      const parent = canvas.parentElement;
      if (!parent) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      const w = Math.max(1, Math.floor(parent.clientWidth * dpr));
      const h = Math.max(1, Math.floor(parent.clientHeight * dpr));
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        gl.viewport(0, 0, w, h);
      }
    }

    function render(now) {
      if (!visible) {
        rafId = null;
        return;
      }
      mouseX += (targetX - mouseX) * 0.05;
      mouseY += (targetY - mouseY) * 0.05;
      const t = reduced ? 2.4 : (now - start) * 0.001;
      gl.uniform2f(uRes, canvas.width, canvas.height);
      gl.uniform1f(uTime, t);
      gl.uniform2f(uMouse, mouseX, mouseY);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
      if (!reduced) {
        rafId = requestAnimationFrame(render);
      }
    }

    window.addEventListener("resize", () => {
      resize();
      if (reduced) render(performance.now());
    });

    if (!reduced) {
      window.addEventListener("pointermove", (e) => {
        targetX = e.clientX / Math.max(1, window.innerWidth);
        targetY = e.clientY / Math.max(1, window.innerHeight);
      }, { passive: true });
    }

    if ("IntersectionObserver" in window) {
      const io = new IntersectionObserver((entries) => {
        visible = Boolean(entries[0]?.isIntersecting);
        if (visible && !rafId && !reduced) {
          rafId = requestAnimationFrame(render);
        }
      });
      io.observe(canvas);
    }

    resize();
    render(performance.now());
  }

  window.CineBeatsBlackHole = { init: initBlackHole };
})();
