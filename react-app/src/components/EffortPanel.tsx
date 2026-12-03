/**
 * EffortPanel — 仿 Claude Code 推理等级面板（dsh-effort-slider 1:1 移植，自 EffortPanel.vue 平移）
 * 黑暗卡 + 辉光边框 + 渐变 + Easy/Intense 刻度标签 + WebGL 火焰轨道 + 发光滑块 + 拖拽点光源。
 * 拖动连续无级，松手吸附到最近档位。
 */
import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type CSSProperties,
  type FocusEvent,
  type RefObject,
  type SyntheticEvent,
} from "react";

const EFFORTS = [
  { id: "off", name: "OFF" },
  { id: "low", name: "Low" },
  { id: "high", name: "High" },
  { id: "max", name: "Ultracode" },
] as const;

const PANEL_W = 280;

export interface EffortPanelProps {
  effort: string;
  className?: string;
  onChangeEffort: (level: string) => void;
  onClose: () => void;
}

/* ═══════════════════════════════════════════════════════
 * WebGL2 fire effect（自 earlyz-app composables/useWebglFire.ts 1:1 平移）
 * three-pass simulation (ignition → blur → composite)，火焰前沿跟随滑块（spring）。
 * React 适配：refs 每帧保持新鲜，effect 循环随 canvas 挂载启动一次。
 * ═══════════════════════════════════════════════════════ */

const VERT = `#version 300 es
  layout(location=0) in vec2 a_pos;
  out vec2 v_uv;
  void main(){ v_uv=a_pos*0.5+0.5; gl_Position=vec4(a_pos,0.0,1.0); }
`;

const FRAG_SIM = `#version 300 es
  precision highp float;
  in vec2 v_uv; out vec4 fc;
  uniform float u_time, u_slider, u_elapsed;
  uniform sampler2D u_back;
  float hash(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
  void main(){
    vec2 uv=v_uv;
    vec2 g=uv*vec2(72.0,6.0);
    vec2 id=floor(g);
    vec2 cf=fract(g);
    float h=hash(id);
    vec2 ap=abs(cf-0.5);
    float cell=smoothstep(0.34,0.22,max(ap.x*0.9,ap.y));
    vec3 prev=texture(u_back,uv).rgb;
    float fade_mask = smoothstep(0.0, 0.4, uv.x);
    vec3 decay = prev * 0.90 * fade_mask;
    float intensity = smoothstep(0.0, 0.2, u_slider) * mix(0.08, 1.0, pow(u_slider, 0.55));
    float t=u_time;
    float cellDelay = h * 1.2;
    float cellAge   = max(u_elapsed - cellDelay, 0.0);
    float ignited   = step(0.001, cellAge);
    float cellSpd   = 0.85 + h * 0.30;
    float eased = 1.0 - pow(1.0 - clamp(cellAge / 2.5, 0.0, 1.0), 3.0);
    float dist  = eased * u_slider * cellSpd * ignited;
    float cellOff = (h - 0.5) * 0.05;
    float front   = max(u_slider - dist - cellOff, 0.02);
    float tail    = max(u_slider - front, 0.001);
    float inZ   = step(front - 0.003, uv.x) * step(uv.x, u_slider + 0.003);
    float dn    = clamp(max(u_slider - uv.x, 0.0) / tail, 0.0, 1.0);
    float bright = pow(1.0 - dn, 0.65);
    bright = max(bright, 0.04 * ignited) * inZ;
    bright *= 1.0 - smoothstep(0.94, 1.05, dn);
    float es = mix(0.15, 0.5, min(u_elapsed / 1.0, 1.0));
    float vy = abs(uv.y - 0.5) * 2.0;
    float vf = pow(max(1.0 - vy * vy * 0.45, 0.0), 0.75);
    float ts = mix(0.85, 1.0, min(u_elapsed / 1.5, 1.0));
    float f1 = sin(uv.x * 30.0 + t * 15.0 * ts + h * 6.28);
    float f2 = sin(uv.x * 17.0 + t * 8.0 * ts + h * 3.14);
    float f3 = sin(uv.x * 52.0 + t * 25.0 * ts + h * 10.0);
    float flame = smoothstep(0.08, 0.92, (f1 + f2 * 0.5 + f3 * 0.25) * 0.35 + 0.5);
    float r1 = sin(dn * 16.0 - t * 5.0 * ts + h * 3.0);
    float r2 = sin(dn * 8.0 - t * 2.5 * ts + h * 5.0);
    float rhythm = smoothstep(-0.15, 0.55, r1) * (r2 * 0.5 + 0.5);
    rhythm = pow(max(rhythm, 0.0), 1.2);
    float avgSpd = dist / max(cellAge, 0.001);
    float age    = max(cellAge - max(u_slider - uv.x, 0.0) / max(avgSpd, 0.001), 0.0);
    float flash  = step(0.0, age) * exp(-age * 3.2);
    float sp  = fract(t * (0.38 + h * 0.15) + h * 7.0);
    float sX  = u_slider - sp * tail;
    float sY  = 0.5 + sin(sp * 11.0 + h * 6.28) * 0.28;
    float spark = smoothstep(0.014, 0.0, abs(uv.x - sX))
                * smoothstep(0.18, 0.0, abs(uv.y - sY))
                * (1.0 - sp) * (1.0 - sp) * es;
    float energy = bright * vf * (flame * 0.42 + rhythm * 0.38)
                 + flash * bright * vf * 0.55
                 + spark * 0.7 * inZ;
    energy *= es * intensity;
    float edgeBase = exp(-pow((uv.x - front) * 18.0, 2.0));
    float ef1 = sin(uv.x * 45.0 + t * 20.0 * ts + h * 6.28) * 0.5 + 0.5;
    float ef2 = sin(uv.x * 28.0 + t * 11.0 * ts + h * 3.14) * 0.5 + 0.5;
    float edge = edgeBase * (0.25 + ef1 * ef2 * 1.5) * 1.6 * intensity * es;
    float leadD    = front - uv.x;
    float leadZone = smoothstep(0.07, 0.0, leadD) * step(0.0, leadD) * vf;
    float h2       = hash(id + vec2(99.0, 33.0));
    float leadF    = sin(leadD * 100.0 + t * 20.0 * ts + h2 * 6.28) * 0.5 + 0.5;
    float leadSpark = leadZone * step(0.6, h2) * leadF * intensity * es * 0.5;
    float total = energy + edge + leadSpark;
    vec3 ember = vec3(0.28, 0.10, 0.58);
    vec3 wpur  = vec3(0.62, 0.32, 1.0);
    vec3 wht   = vec3(1.0, 0.94, 0.98);
    float temp = 1.0 - dn;
    vec3 col   = mix(ember, wpur, temp);
    col        = mix(col, wht, pow(temp, 4.5));
    col       *= total;
    float pulse = sin(t * 2.8) * 0.15 + 1.0;
    float core  = exp(-pow((uv.x - u_slider) * 16.0, 2.0));
    col += wht * core * 2.2 * pulse * intensity * es;
    col += wpur * exp(-pow((uv.x - u_slider) * 3.5, 2.0)) * 0.12 * intensity * es;
    col *= cell;
    col *= fade_mask;
    fc = vec4(min(decay + col, vec3(1.5)), 1.0);
  }
`;

const FRAG_BLUR = `#version 300 es
  precision highp float;
  in vec2 v_uv; out vec4 fc;
  uniform sampler2D u_tex;
  uniform vec2 u_dir, u_res;
  uniform float u_ext;
  vec3 s(vec2 uv){
    vec3 c=texture(u_tex,uv).rgb;
    return u_ext>0.5 && dot(c,vec3(0.2126,0.7152,0.0722))<0.3 ? vec3(0.0) : c;
  }
  void main(){
    vec2 o=u_dir*1.8/u_res;
    vec3 r=s(v_uv)*0.227027;
    r+=s(v_uv+o)*0.194595;    r+=s(v_uv-o)*0.194595;
    r+=s(v_uv+o*2.0)*0.121622;r+=s(v_uv-o*2.0)*0.121622;
    r+=s(v_uv+o*3.0)*0.054054;r+=s(v_uv-o*3.0)*0.054054;
    fc=vec4(r,1.0);
  }
`;

const FRAG_COMP = `#version 300 es
  precision highp float;
  in vec2 v_uv; out vec4 fc;
  uniform sampler2D u_scene, u_glow;
  void main(){
    vec3 s=texture(u_scene,v_uv).rgb;
    vec3 g=texture(u_glow,v_uv).rgb;
    fc=vec4(1.0-exp(-(s+g*1.2+s*g*0.35)*1.15),1.0);
  }
`;

/**
 * 启动火焰循环（自 useWebglFire.ts 平移）。
 * @param canvasRef - canvas 元素 ref。
 * @param sliderRef - 0..1 滑块位置 ref（每帧读取，组件渲染时保持新鲜）。
 * @param activeRef - 火焰是否燃烧。
 */
function useWebglFire(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  sliderRef: RefObject<number>,
  activeRef: RefObject<boolean>,
): void {
  useEffect(() => {
    const canvas = canvasRef.current;
    if (canvas === null) return;
    const c: HTMLCanvasElement = canvas;
    const gl = c.getContext("webgl2", { preserveDrawingBuffer: false, antialias: false });
    if (gl === null) return;
    const g: WebGL2RenderingContext = gl;

    let rafId: number | null = null;
    let resizeObserver: ResizeObserver | null = null;
    let resizeDebounce: number | undefined;
    let loopRunning = false;
    let idleFrames = 0;
    let startTime: number | null = null;
    let springValue = 0.7;
    let springVelocity = 0;
    let lastSpringTime = 0;

    const MAX_IDLE = 180;
    const SPRING_STIFFNESS = 7;
    const SPRING_DAMP = 0.55;

    let simProg: WebGLProgram | null = null;
    let blurProg: WebGLProgram | null = null;
    let compProg: WebGLProgram | null = null;
    let vao: WebGLVertexArrayObject | null = null;
    let vbo: WebGLBuffer | null = null;
    let programsReady = false;
    let simA: { fbo: WebGLFramebuffer; tex: WebGLTexture } | null = null;
    let simB: { fbo: WebGLFramebuffer; tex: WebGLTexture } | null = null;
    let blurH: { fbo: WebGLFramebuffer; tex: WebGLTexture } | null = null;
    let blurV: { fbo: WebGLFramebuffer; tex: WebGLTexture } | null = null;

    const U: Record<string, WebGLUniformLocation | null> = {};

    const onContextLost = (e: Event): void => e.preventDefault();
    const onContextRestored = (): void => {
      programsReady = false;
      compilePrograms();
      if (programsReady) {
        resize();
        if (sliderRef.current > 0) ensureLoop();
      }
    };

    function compileShader(type: number, src: string): WebGLShader | null {
      const sh = g.createShader(type);
      if (sh === null) return null;
      g.shaderSource(sh, src);
      g.compileShader(sh);
      if (!g.getShaderParameter(sh, g.COMPILE_STATUS)) {
        g.deleteShader(sh);
        return null;
      }
      return sh;
    }

    function linkProgram(vsSrc: string, fsSrc: string): WebGLProgram | null {
      const v = compileShader(g.VERTEX_SHADER, vsSrc);
      const f = compileShader(g.FRAGMENT_SHADER, fsSrc);
      if (v === null || f === null) return null;
      const p = g.createProgram();
      if (p === null) return null;
      g.attachShader(p, v);
      g.attachShader(p, f);
      g.bindAttribLocation(p, 0, "a_pos");
      g.linkProgram(p);
      g.deleteShader(v);
      g.deleteShader(f);
      if (!g.getProgramParameter(p, g.LINK_STATUS)) return null;
      return p;
    }

    function compilePrograms(): void {
      simProg = linkProgram(VERT, FRAG_SIM);
      blurProg = linkProgram(VERT, FRAG_BLUR);
      compProg = linkProgram(VERT, FRAG_COMP);
      if (simProg === null || blurProg === null || compProg === null) return;

      vao = g.createVertexArray();
      g.bindVertexArray(vao);
      vbo = g.createBuffer();
      g.bindBuffer(g.ARRAY_BUFFER, vbo);
      g.bufferData(g.ARRAY_BUFFER, new Float32Array([
        -1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1,
      ]), g.STATIC_DRAW);
      g.enableVertexAttribArray(0);
      g.vertexAttribPointer(0, 2, g.FLOAT, false, 0, 0);

      U.simTime = g.getUniformLocation(simProg, "u_time");
      U.simSlider = g.getUniformLocation(simProg, "u_slider");
      U.simElapsed = g.getUniformLocation(simProg, "u_elapsed");
      U.simBack = g.getUniformLocation(simProg, "u_back");
      U.blurDir = g.getUniformLocation(blurProg, "u_dir");
      U.blurExt = g.getUniformLocation(blurProg, "u_ext");
      U.blurTex = g.getUniformLocation(blurProg, "u_tex");
      U.blurRes = g.getUniformLocation(blurProg, "u_res");
      U.compScene = g.getUniformLocation(compProg, "u_scene");
      U.compGlow = g.getUniformLocation(compProg, "u_glow");

      programsReady = true;
    }

    function makeFBO(): { fbo: WebGLFramebuffer; tex: WebGLTexture } | null {
      const fbo = g.createFramebuffer();
      const tex = g.createTexture();
      if (fbo === null || tex === null) return null;
      g.bindFramebuffer(g.FRAMEBUFFER, fbo);
      g.bindTexture(g.TEXTURE_2D, tex);
      g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, c.width, c.height, 0, g.RGBA, g.UNSIGNED_BYTE, null);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MIN_FILTER, g.LINEAR);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MAG_FILTER, g.LINEAR);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE);
      g.framebufferTexture2D(g.FRAMEBUFFER, g.COLOR_ATTACHMENT0, g.TEXTURE_2D, tex, 0);
      g.clearColor(0, 0, 0, 1);
      g.clear(g.COLOR_BUFFER_BIT);
      return { fbo, tex };
    }

    function createFBOs(): void {
      simA = makeFBO();
      simB = makeFBO();
      blurH = makeFBO();
      blurV = makeFBO();
    }

    function destroyFBO(entry: { fbo: WebGLFramebuffer; tex: WebGLTexture } | null): void {
      if (entry === null) return;
      g.deleteFramebuffer(entry.fbo);
      g.deleteTexture(entry.tex);
    }

    function destroyFBOs(): void {
      destroyFBO(simA); simA = null;
      destroyFBO(simB); simB = null;
      destroyFBO(blurH); blurH = null;
      destroyFBO(blurV); blurV = null;
    }

    function destroyPrograms(): void {
      if (simProg !== null) g.deleteProgram(simProg);
      if (blurProg !== null) g.deleteProgram(blurProg);
      if (compProg !== null) g.deleteProgram(compProg);
      if (vao !== null) g.deleteVertexArray(vao);
      if (vbo !== null) g.deleteBuffer(vbo);
      simProg = blurProg = compProg = null;
      vao = null;
      vbo = null;
      programsReady = false;
    }

    function resize(): void {
      const rect = c.getBoundingClientRect();
      const w = rect.width || c.clientWidth || 132;
      const h = rect.height || c.clientHeight || 30;
      if (!w || !h) return;
      const dpr = window.devicePixelRatio || 1;
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
      destroyFBOs();
      createFBOs();
    }

    function ensureLoop(): void {
      if (simA === null || simB === null) {
        resize();
        if (simA === null || simB === null) return;
      }
      if (loopRunning) {
        idleFrames = 0;
        return;
      }
      loopRunning = true;
      idleFrames = 0;
      // 重新点火：elapsed 从 0 开始，火焰从滑块位置蔓延、渐强（原版动画）。
      startTime = performance.now();
      lastSpringTime = performance.now();
      springValue = sliderRef.current;
      springVelocity = 0;
      g.bindFramebuffer(g.FRAMEBUFFER, simA.fbo);
      g.clear(g.COLOR_BUFFER_BIT);
      g.bindFramebuffer(g.FRAMEBUFFER, simB.fbo);
      g.clear(g.COLOR_BUFFER_BIT);
      rafId = requestAnimationFrame(render);
    }

    function renderFrame(t: number): void {
      const now = performance.now();
      const dt = Math.min((now - lastSpringTime) / 1000, 0.05);
      lastSpringTime = now;

      const target = sliderRef.current;
      if (springValue < target) {
        const force = (target - springValue) * SPRING_STIFFNESS;
        springVelocity += force * dt;
        springVelocity *= 1 - SPRING_DAMP * dt * 6;
        springValue += springVelocity * dt;
        if (springValue > target) {
          springValue = target;
          springVelocity = 0;
        }
      } else {
        springValue = target;
        springVelocity = 0;
      }

      if (sliderRef.current <= 0 && !activeRef.current) {
        if (++idleFrames > MAX_IDLE) {
          loopRunning = false;
          rafId = null;
          return;
        }
        return;
      }
      idleFrames = 0;

      const elapsed = startTime !== null ? (now - startTime) / 1000 : 0;

      g.viewport(0, 0, c.width, c.height);

      if (simB !== null && simProg !== null && blurProg !== null && compProg !== null
        && blurH !== null && blurV !== null && simA !== null) {
        g.bindFramebuffer(g.FRAMEBUFFER, simB.fbo);
        g.useProgram(simProg);
        g.uniform1f(U.simTime ?? null, t * 0.001);
        g.uniform1f(U.simSlider ?? null, springValue);
        g.uniform1f(U.simElapsed ?? null, elapsed);
        g.activeTexture(g.TEXTURE0);
        g.bindTexture(g.TEXTURE_2D, simA.tex);
        g.uniform1i(U.simBack ?? null, 0);
        g.drawArrays(g.TRIANGLES, 0, 6);

        g.useProgram(blurProg);
        g.uniform2f(U.blurRes ?? null, c.width, c.height);
        g.bindFramebuffer(g.FRAMEBUFFER, blurH.fbo);
        g.uniform2f(U.blurDir ?? null, 1.0, 0.0);
        g.uniform1f(U.blurExt ?? null, 1.0);
        g.bindTexture(g.TEXTURE_2D, simB.tex);
        g.uniform1i(U.blurTex ?? null, 0);
        g.drawArrays(g.TRIANGLES, 0, 6);

        g.bindFramebuffer(g.FRAMEBUFFER, blurV.fbo);
        g.uniform2f(U.blurDir ?? null, 0.0, 1.0);
        g.uniform1f(U.blurExt ?? null, 0.0);
        g.bindTexture(g.TEXTURE_2D, blurH.tex);
        g.drawArrays(g.TRIANGLES, 0, 6);

        g.bindFramebuffer(g.FRAMEBUFFER, null);
        g.useProgram(compProg);
        g.activeTexture(g.TEXTURE0);
        g.bindTexture(g.TEXTURE_2D, simB.tex);
        g.uniform1i(U.compScene ?? null, 0);
        g.activeTexture(g.TEXTURE1);
        g.bindTexture(g.TEXTURE_2D, blurV.tex);
        g.uniform1i(U.compGlow ?? null, 1);
        g.drawArrays(g.TRIANGLES, 0, 6);

        const tmp = simA;
        simA = simB;
        simB = tmp;
      }
    }

    function render(t: number): void {
      renderFrame(t);
      if (loopRunning) rafId = requestAnimationFrame(render);
    }

    c.addEventListener("webglcontextlost", onContextLost);
    c.addEventListener("webglcontextrestored", onContextRestored);

    compilePrograms();
    if (programsReady) {
      resizeObserver = new ResizeObserver(() => {
        window.clearTimeout(resizeDebounce);
        resizeDebounce = window.setTimeout(resize, 80);
      });
      resizeObserver.observe(canvas);
      resize();
      if (sliderRef.current > 0) ensureLoop();
    }

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      window.clearTimeout(resizeDebounce);
      loopRunning = false;
      destroyFBOs();
      destroyPrograms();
      c.removeEventListener("webglcontextlost", onContextLost);
      c.removeEventListener("webglcontextrestored", onContextRestored);
    };
  }, [canvasRef]);
}

/* ═══════════════════════════════════════════════════════
 * 组件
 * ═══════════════════════════════════════════════════════ */

export default function EffortPanel({ effort, className, onChangeEffort, onClose }: EffortPanelProps) {
  const [dragging, setDragging] = useState(false);
  const [rawValue, setRawValue] = useState(0);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  // WebGL 循环每帧读取（渲染期赋值保持新鲜；Vue 版 watch 的 React 等价物）
  const fireSliderRef = useRef(0.85);
  const fireActiveRef = useRef(true);
  // 原版遗留：仅赋值从不读取（1:1 保留）
  const slider01Ref = useRef(0.85);

  const step100 = 100 / (EFFORTS.length - 1);
  const currentIdx = (() => {
    const i = EFFORTS.findIndex((e) => e.id === effort);
    return i >= 0 ? i : 2;
  })();
  const level = EFFORTS[currentIdx]!;
  const displayName = level.id === "off" ? "OFF" : level.id === "max" ? "Ultracode" : level.name;
  const usable = EFFORTS.length >= 2;
  const displayIndex = usable ? Math.round((dragging ? rawValue : currentIdx * step100) / step100) : 0;
  const slider100 = dragging ? rawValue : currentIdx * step100;

  // 火焰前沿保底可见（最低档也有火苗，拖动时跟随滑块）
  const sliderFire = 0.15 + (slider100 / 100) * 0.85;
  fireSliderRef.current = sliderFire;

  useWebglFire(canvasRef, fireSliderRef, fireActiveRef);

  function onInput(e: ChangeEvent<HTMLInputElement>) {
    if (!usable) return;
    const v = Number(e.target.value);
    setRawValue(Math.max(0, Math.min(100, v)));
    setDragging(true);
    slider01Ref.current = 0.15 + (v / 100) * 0.85;
  }
  function commit(e: SyntheticEvent<HTMLInputElement> | FocusEvent<HTMLInputElement>) {
    if (!usable) return;
    const v = Number((e.target as HTMLInputElement).value);
    const idx = Math.round(v / step100);
    setRawValue(idx * step100);
    setDragging(false);
    slider01Ref.current = 0.15 + ((idx * step100) / 100) * 0.85;
    const lv = EFFORTS[idx];
    if (lv) onChangeEffort(lv.id);
  }
  function onDown() {
    setDragging(true);
    slider01Ref.current = Math.min(Math.max((rawValue || currentIdx * step100) / 100, 0), 1);
  }
  const maskP = Math.max(slider100 - 1.5, 0);
  const maskFade = Math.min(slider100 + 1.5, 100);
  const fireStyle: CSSProperties = {
    maskImage: `linear-gradient(to right, black 0%, black ${maskP}%, transparent ${maskFade}%)`,
    WebkitMaskImage: `linear-gradient(to right, black 0%, black ${maskP}%, transparent ${maskFade}%)`,
  };
  const pointLightStyle: CSSProperties = {
    left: `${22 + (sliderFire / 100) * (PANEL_W - 44)}px`,
    top: "76px",
  };

  return (
    <div className={`panel${className ? ` ${className}` : ""}`} data-effort-panel="true">
      <div className="glow" />
      <div className="inner">
        <div className="head">
          <div className="headLeft">
            <span className="labelText">Effort</span>
            <span
              key={displayName}
              className={`status level${displayIndex}${displayIndex === EFFORTS.length - 1 ? " statusGlow" : ""}`}
            >
              {displayName}
            </span>
          </div>
          <button type="button" className="close" aria-label="关闭" onClick={onClose}>
            ×
          </button>
        </div>

        <div className="levelLabels">
          {EFFORTS.map((entry, labelIndex) => (
            <span
              key={entry.id}
              className={`levelLabel${labelIndex === displayIndex ? " levelLabelActive" : ""}`}
              style={{ left: `${10 + (labelIndex / Math.max(EFFORTS.length - 1, 1)) * 80}%` }}
            >
              {labelIndex === 0
                ? "OFF"
                : labelIndex === EFFORTS.length - 1
                  ? "MAX"
                  : displayIndex === labelIndex
                    ? displayName
                    : entry.name}
            </span>
          ))}
        </div>

        {/* 轨道：canvas 常驻 DOM，WebGL hook 挂载时初始化 */}
        <div className="trackWrapper">
          <div className="trackBg" />
          <div className="dotsLayer">
            {EFFORTS.map((_, dotIndex) => (
              <span
                key={dotIndex}
                className={`dot${dotIndex === displayIndex ? " dotActive" : ""}`}
                style={{ left: `${10 + (dotIndex / Math.max(EFFORTS.length - 1, 1)) * 80}%` }}
              />
            ))}
          </div>
          <canvas ref={canvasRef} className="fire" style={fireStyle} />
          <div className={`pointLight${dragging ? " pointLightOn" : ""}`} style={pointLightStyle} />
          <input
            type="range"
            min={0}
            max={100}
            step={1}
            value={dragging ? rawValue : currentIdx * step100}
            disabled={!usable}
            className={`range${dragging ? " rangeGlow" : ""}`}
            onChange={onInput}
            onPointerDown={onDown}
            onPointerUp={commit}
            onPointerCancel={commit}
            onBlur={commit}
            aria-label="推理等级"
          />
        </div>
      </div>
      <style>{`/* EffortPanel.vue <style scoped> 1:1 平移（class 名一一对应，深色紫主题固定） */
.panel {
  user-select: none; z-index: 10; pointer-events: auto;
  width: 280px; position: absolute; bottom: 0; right: 0;
}
.glow {
  opacity: .6; filter: blur(8px); z-index: 0; pointer-events: none;
  background: linear-gradient(135deg, #a855f74d, #3b82f626, #a855f733);
  border-radius: 18px; position: absolute; inset: -3px;
}
.inner {
  z-index: 1; position: relative;
  background: linear-gradient(160deg, #0e0a16 0%, #140e20 50%, #0c0818 100%);
  border: 1px solid #a855f71f; border-radius: 13px; padding: 14px 16px 12px;
  box-shadow: 0 8px 32px rgba(0,0,0,.5), inset 0 1px rgba(255,255,255,.04);
}
.head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 2px; }
.headLeft { display: inline-flex; align-items: center; gap: 7px; font-size: 14px; font-weight: 500; overflow: hidden; }
.labelText { color: #8880a0; letter-spacing: .03em; font-weight: 600; }
.status {
  color: #aaa0c0; text-transform: uppercase; vertical-align: middle;
  font-family: Georgia, 'Palatino Linotype', serif; font-style: italic; font-weight: 700;
  transition: color .4s linear, text-shadow .4s linear;
  display: inline-block;
}
.status.level0 { color: #c882a0bf; }
.status.level1 { color: #c8aa82bf; }
.status.level2 { color: #82aac8bf; }
.status.level3 { color: #c084fcf2; text-shadow: 0 0 10px #a855f7b3; }
.status.level4 { color: #d8b4fe; text-shadow: 0 0 12px #a855f7; }
.status.statusGlow { color: #c084fc; text-shadow: 0 0 14px #a855f7b3; }
.close {
  color: #8880a0; cursor: pointer; background: #a855f714;
  border: 1px solid #a855f72e; border-radius: 7px;
  display: inline-flex; justify-content: center; align-items: center;
  width: 24px; height: 24px; font-size: 13px; line-height: 1;
}
.close:hover { color: #e8e0f0; background: #a855f729; border-color: #a855f766; }
.levelLabels { height: 15px; margin-bottom: 4px; position: relative; }
.levelLabel {
  color: #6a6080; letter-spacing: .04em; text-transform: uppercase;
  font-size: 10px; font-weight: 700; transition: color .15s linear;
  position: absolute; top: 0; transform: translateX(-50%);
  white-space: nowrap;
}
.levelLabelActive { color: #c084fc; }
.trackWrapper {
  isolation: isolate; position: relative; overflow: hidden;
  background: #08050e; border: 1px solid #a855f714; border-radius: 8px; height: 32px;
}
.trackBg { z-index: 0; background: linear-gradient(135deg, #0c0518, #06030c); position: absolute; inset: 0; }
.dotsLayer { pointer-events: none; z-index: 1; position: absolute; inset: 0; }
.dot {
  background: #a855f740; border-radius: 50%;
  width: 4px; height: 4px; transition: background .15s linear, box-shadow .15s linear;
  position: absolute; top: 50%; transform: translateY(-50%);
}
.dotActive { background: #c084fc; box-shadow: 0 0 8px #a855f7e6; }
.fire {
  pointer-events: none; mix-blend-mode: screen; z-index: 2;
  width: 100%; height: 100%; position: absolute; inset: 0;
}
.pointLight {
  pointer-events: none; z-index: 3; opacity: 0;
  background: radial-gradient(circle, #a855f733 0%, #a855f70f 30%, #a855f704 55%, transparent 70%);
  border-radius: 50%; width: 150px; height: 150px;
  transition: opacity .25s linear;
  position: absolute; transform: translate(-50%, -50%);
}
.pointLightOn { opacity: 1; }
.range {
  -webkit-appearance: none; appearance: none; cursor: pointer; z-index: 5;
  background: none; outline: none; width: 100%; height: 100%;
  margin: 0; padding: 0; position: absolute; inset: 0;
}
.range::-webkit-slider-thumb {
  -webkit-appearance: none; cursor: grab;
  background: linear-gradient(145deg, #e8e0f0 0%, #c8b8e0 50%, #b8a8d8 100%);
  border: none; border-radius: 8px; width: 28px; height: 28px;
  transition: box-shadow .5s linear, transform .35s linear;
  box-shadow: 0 2px 8px rgba(0,0,0,.4), 0 0 0 1px #a855f726, inset 0 1px rgba(255,255,255,.5);
}
.range::-webkit-slider-thumb:active {
  cursor: grabbing; transform: scale(.92);
  box-shadow: 0 1px 4px rgba(0,0,0,.5), 0 0 0 1px #a855f740;
}
.range.rangeGlow::-webkit-slider-thumb {
  box-shadow: 0 2px 8px rgba(0,0,0,.4), 0 0 0 1px #a855f74d,
    0 0 20px #a855f759, 0 0 40px #a855f726, inset 0 1px rgba(255,255,255,.5);
}
.range.rangeGlow::-webkit-slider-thumb:active {
  box-shadow: 0 1px 4px rgba(0,0,0,.5), 0 0 0 1px #a855f766,
    0 0 24px #a855f766, 0 0 48px #a855f733;
}
.range::-moz-range-thumb {
  cursor: grab;
  background: linear-gradient(145deg, #e8e0f0 0%, #c8b8e0 50%, #b8a8d8 100%);
  border: none; border-radius: 7px; width: 26px; height: 26px;
  box-shadow: 0 2px 8px rgba(0,0,0,.4), 0 0 0 1px #a855f726;
}
.range::-moz-range-thumb:active { cursor: grabbing; transform: scale(.95); }
.range::-moz-range-track { background: none; border: none; height: 32px; }
`}</style>
    </div>
  );
}
