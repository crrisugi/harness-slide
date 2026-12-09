/**
 * Real-time client-side pixel-diff heatmap renderer.
 * Uses WebGL2 fragment shader when available, with an exact Canvas2D fallback.
 */

const VERT_SRC = `#version 300 es
in vec2 a_pos;
out vec2 v_uv;
void main() {
  v_uv = vec2((a_pos.x + 1.0) * 0.5, 1.0 - (a_pos.y + 1.0) * 0.5);
  gl_Position = vec4(a_pos, 0.0, 1.0);
}`;

const FRAG_SRC = `#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_before;
uniform sampler2D u_after;
uniform float u_tolerance;
uniform float u_opacity;
out vec4 fragColor;
void main() {
  vec4 b = texture(u_before, v_uv);
  vec4 a = texture(u_after, v_uv);
  vec3 d = abs(a.rgb - b.rgb);
  float m = max(d.r, max(d.g, d.b));
  if (m > u_tolerance) {
    float intensity = clamp(0.45 + m * 0.55, 0.45, 1.0);
    vec3 heat = vec3(0.94, 0.27, 0.27);
    vec3 baseDim = mix(a.rgb, vec3(0.08, 0.09, 0.12), 0.35);
    fragColor = vec4(mix(baseDim, heat, u_opacity * intensity), 1.0);
  } else {
    fragColor = vec4(mix(a.rgb, vec3(dot(a.rgb, vec3(0.299, 0.587, 0.114))), 0.22), 1.0);
  }
}`;

export interface HeatmapRenderer {
  readonly engine: "webgl2" | "canvas2d";
  render(toleranceInt: number, opacity: number): void;
  dispose(): void;
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = (err) => reject(err);
    img.src = src;
  });
}

function compileShader(gl: WebGL2RenderingContext, type: number, src: string): WebGLShader | null {
  const sh = gl.createShader(type);
  if (!sh) return null;
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    gl.deleteShader(sh);
    return null;
  }
  return sh;
}

export async function createHeatmapRenderer(
  canvas: HTMLCanvasElement,
  beforeUri: string,
  afterUri: string,
): Promise<HeatmapRenderer | null> {
  const [imgBefore, imgAfter] = await Promise.all([loadImage(beforeUri), loadImage(afterUri)]);
  if (!canvas.isConnected) return null;

  const w = imgAfter.naturalWidth || imgBefore.naturalWidth || 1280;
  const h = imgAfter.naturalHeight || imgBefore.naturalHeight || 720;
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }

  const gl = canvas.getContext("webgl2", { premultipliedAlpha: false, preserveDrawingBuffer: true });
  if (gl) {
    const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
    if (vs && fs) {
      const prog = gl.createProgram();
      if (prog) {
        gl.attachShader(prog, vs);
        gl.attachShader(prog, fs);
        gl.linkProgram(prog);
        if (gl.getProgramParameter(prog, gl.LINK_STATUS)) {
          gl.useProgram(prog);
          const buf = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, buf);
          gl.bufferData(
            gl.ARRAY_BUFFER,
            new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]),
            gl.STATIC_DRAW,
          );
          const loc = gl.getAttribLocation(prog, "a_pos");
          gl.enableVertexAttribArray(loc);
          gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

          const makeTex = (unit: number, img: HTMLImageElement): WebGLTexture | null => {
            const tex = gl.createTexture();
            gl.activeTexture(gl.TEXTURE0 + unit);
            gl.bindTexture(gl.TEXTURE_2D, tex);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
            return tex;
          };

          const t0 = makeTex(0, imgBefore);
          const t1 = makeTex(1, imgAfter);
          gl.uniform1i(gl.getUniformLocation(prog, "u_before"), 0);
          gl.uniform1i(gl.getUniformLocation(prog, "u_after"), 1);
          const uToleranceLoc = gl.getUniformLocation(prog, "u_tolerance");
          const uOpacityLoc = gl.getUniformLocation(prog, "u_opacity");

          let disposed = false;
          return {
            engine: "webgl2",
            render(toleranceInt: number, opacity: number): void {
              if (disposed) return;
              gl.useProgram(prog);
              gl.activeTexture(gl.TEXTURE0);
              gl.bindTexture(gl.TEXTURE_2D, t0);
              gl.activeTexture(gl.TEXTURE1);
              gl.bindTexture(gl.TEXTURE_2D, t1);
              gl.bindBuffer(gl.ARRAY_BUFFER, buf);
              gl.enableVertexAttribArray(loc);
              gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
              gl.uniform1f(uToleranceLoc, toleranceInt / 255.0);
              gl.uniform1f(uOpacityLoc, opacity);
              gl.viewport(0, 0, w, h);
              gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
            },
            dispose(): void {
              if (disposed) return;
              disposed = true;
              gl.deleteTexture(t0);
              gl.deleteTexture(t1);
              gl.deleteBuffer(buf);
              gl.deleteProgram(prog);
              gl.deleteShader(vs);
              gl.deleteShader(fs);
            },
          };
        }
        gl.deleteProgram(prog);
      }
      gl.deleteShader(vs);
      gl.deleteShader(fs);
    }
  }

  // Canvas2D exact fallback
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const offA = document.createElement("canvas");
  offA.width = w;
  offA.height = h;
  const ctxA = offA.getContext("2d");
  if (!ctxA) return null;

  ctxA.drawImage(imgBefore, 0, 0, w, h);
  ctx.drawImage(imgAfter, 0, 0, w, h);

  let dataA: Uint8ClampedArray | null = ctxA.getImageData(0, 0, w, h).data;
  let dataB: Uint8ClampedArray | null = ctx.getImageData(0, 0, w, h).data;
  const outImg = ctx.createImageData(w, h);
  const outData = outImg.data;
  let disposed = false;

  return {
    engine: "canvas2d",
    render(toleranceInt: number, opacity: number): void {
      if (disposed || !dataA || !dataB) return;
      for (let i = 0; i < dataB.length; i += 4) {
        const rB = dataB[i];
        const gB = dataB[i + 1];
        const bB = dataB[i + 2];
        const dr = Math.abs(rB - dataA[i]);
        const dg = Math.abs(gB - dataA[i + 1]);
        const db = Math.abs(bB - dataA[i + 2]);
        const m = Math.max(dr, dg, db);
        if (m > toleranceInt) {
          const alpha = opacity * Math.min(1, 0.45 + (m / 255) * 0.55);
          outData[i] = Math.round(rB * (1 - alpha) + 240 * alpha);
          outData[i + 1] = Math.round(gB * (1 - alpha) + 68 * alpha);
          outData[i + 2] = Math.round(bB * (1 - alpha) + 68 * alpha);
        } else {
          const lum = Math.round(rB * 0.299 + gB * 0.587 + bB * 0.114);
          outData[i] = Math.round(rB * 0.78 + lum * 0.22);
          outData[i + 1] = Math.round(gB * 0.78 + lum * 0.22);
          outData[i + 2] = Math.round(bB * 0.78 + lum * 0.22);
        }
        outData[i + 3] = dataB[i + 3];
      }
      ctx.putImageData(outImg, 0, 0);
    },
    dispose(): void {
      disposed = true;
      dataA = null;
      dataB = null;
    },
  };
}

export async function renderHeatmapToCanvas(
  canvas: HTMLCanvasElement,
  beforeUri: string,
  afterUri: string,
  toleranceInt: number,
  opacity: number,
): Promise<"webgl2" | "canvas2d"> {
  const renderer = await createHeatmapRenderer(canvas, beforeUri, afterUri);
  if (!renderer) return "canvas2d";
  renderer.render(toleranceInt, opacity);
  const engine = renderer.engine;
  renderer.dispose();
  return engine;
}
