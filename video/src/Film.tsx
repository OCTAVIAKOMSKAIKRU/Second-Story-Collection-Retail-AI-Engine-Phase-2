import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig, Easing } from "remotion";
import { TransitionSeries, linearTiming } from "@remotion/transitions";
import { fade } from "@remotion/transitions/fade";
import { loadFont as loadPoppins } from "@remotion/google-fonts/Poppins";
import { loadFont as loadCormorant } from "@remotion/google-fonts/CormorantGaramond";
import { loadFont as loadPlex } from "@remotion/google-fonts/IBMPlexMono";

// A quieter, product-film cut: one idea per frame, centred type, devices on a dark ground.
// Same palette as the brand system; the ground is the brand's ink rather than its cream.
const C = { cream: "#F7F8F2", soft: "#EBEDDF", sage: "#BDC497", olive: "#576553", dark: "#333B30", clay: "#CC5833", ink: "#2a2e27", sand: "#d1be9c" };
const GROUND = "#1d211b";
const pop = loadPoppins("normal", { weights: ["400", "600", "800"], subsets: ["latin"] }).fontFamily;
const ser = loadCormorant("italic", { weights: ["300"], subsets: ["latin"] }).fontFamily;
const mono = loadPlex("normal", { weights: ["400"], subsets: ["latin"] }).fontFamily;
const ease = Easing.bezier(0.16, 1, 0.3, 1);

const prog = (f: number, a: number, b: number) => interpolate(f, [a, b], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });

// Text that arrives out of a soft blur, the way product films do it.
const Reveal: React.FC<{ at: number; out?: number; children: React.ReactNode; style?: React.CSSProperties }> = ({ at, out, children, style }) => {
  const f = useCurrentFrame();
  const i = prog(f, at, at + 28);
  const o = out === undefined ? 1 : 1 - prog(f, out, out + 18);
  return <div style={{ opacity: i * o, filter: `blur(${(1 - i) * 18 + (1 - o) * 12}px)`, transform: `translateY(${(1 - i) * 24}px) scale(${0.98 + i * 0.02})`, ...style }}>{children}</div>;
};
const Big: React.FC<{ children: React.ReactNode; size?: number; color?: string }> = ({ children, size = 120, color = C.cream }) => (
  <div style={{ font: `600 ${size}px/1.04 ${pop}`, letterSpacing: "-0.045em", color, textAlign: "center" }}>{children}</div>
);
const Soft: React.FC<{ children: React.ReactNode; size?: number }> = ({ children, size = 40 }) => (
  <div style={{ font: `400 ${size}px/1.45 ${pop}`, color: "rgba(247,248,242,0.62)", textAlign: "center", letterSpacing: "-0.01em" }}>{children}</div>
);
const Ital: React.FC<{ children: React.ReactNode; color?: string }> = ({ children, color = C.sage }) => (
  <span style={{ font: `italic 300 1.12em ${ser}`, letterSpacing: 0, color }}>{children}</span>
);
const Glow: React.FC<{ color?: string; x?: string; y?: string; size?: number; strength?: number }> = ({ color = C.olive, x = "50%", y = "60%", size = 1400, strength = 0.55 }) => (
  <AbsoluteFill style={{ background: `radial-gradient(${size}px ${size * 0.6}px at ${x} ${y}, ${color}${Math.round(strength * 255).toString(16).padStart(2, "0")}, transparent 70%)` }} />
);
const Ground: React.FC<{ children: React.ReactNode; light?: boolean }> = ({ children, light }) => (
  <AbsoluteFill style={{ background: light ? C.cream : GROUND, alignItems: "center", justifyContent: "center", fontFamily: pop }}>{children}</AbsoluteFill>
);

// Devices: drawn, not photographed, so nothing implies a brand of hardware.
const Laptop: React.FC<{ src: string; width?: number; scroll?: [number, number] }> = ({ src, width = 1280, scroll = [0, 0] }) => {
  const f = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const t = prog(f, 0, durationInFrames);
  const h = width * (900 / 1440);
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center" }}>
      <div style={{ padding: 18, borderRadius: 34, background: "#0f110e", boxShadow: "0 0 0 2px #3a3f37 inset" }}>
        <div style={{ width, height: h, borderRadius: 14, overflow: "hidden", background: C.cream }}>
          <Img src={staticFile(src)} style={{ width: "100%", transform: `translateY(${-(scroll[0] + (scroll[1] - scroll[0]) * t)}px)` }} />
        </div>
      </div>
      <div style={{ width: width * 1.16, height: 26, borderRadius: "0 0 40px 40px", background: "linear-gradient(#4a5046, #22261f)" }} />
    </div>
  );
};
const Phone: React.FC<{ src: string; height?: number }> = ({ src, height = 860 }) => {
  const w = height * (390 / 844);
  return (
    <div style={{ padding: 14, borderRadius: 72, background: "#0f110e", boxShadow: "0 0 0 2px #3a3f37 inset" }}>
      <div style={{ width: w, height, borderRadius: 58, overflow: "hidden", background: C.cream, position: "relative" }}>
        <Img src={staticFile(src)} style={{ width: "100%" }} />
        <div style={{ position: "absolute", top: 14, left: "50%", width: 120, height: 34, marginLeft: -60, borderRadius: 20, background: "#0f110e" }} />
      </div>
    </div>
  );
};

// Scenes -----------------------------------------------------------------------------------
const Open = () => (
  <Ground>
    <Glow color={C.olive} strength={0.35} />
    <Reveal at={8} out={70} style={{ position: "absolute" }}><Big size={110}>Every piece has a story.</Big></Reveal>
    <Reveal at={92} style={{ position: "absolute" }}><Big size={110}>Now it has <Ital>a home.</Ital></Big></Reveal>
  </Ground>
);

const Hero = () => {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame: f - 10, fps, config: { damping: 30, mass: 1.4 } });
  return (
    <Ground>
      <Glow color={C.sage} y="75%" strength={0.22} size={1800} />
      <div style={{ position: "absolute", top: 90, width: "100%" }}>
        <Reveal at={0}><div style={{ font: `400 22px ${mono}`, letterSpacing: "0.3em", color: C.sage, textAlign: "center", textTransform: "uppercase" }}>The Second Story Collective</div></Reveal>
        <Reveal at={6} style={{ marginTop: 18 }}><Big size={128}>2S Collection</Big></Reveal>
        <Reveal at={16} style={{ marginTop: 14 }}><Soft>Pre-loved pieces, graded honestly.</Soft></Reveal>
      </div>
      <div style={{ position: "absolute", top: 400, perspective: 2400 }}>
        <div style={{ transform: `rotateX(${(1 - s) * 38}deg) translateY(${(1 - s) * 260}px) scale(${0.88 + s * 0.12})`, transformOrigin: "50% 100%", opacity: s }}>
          <Laptop src="film_d_home.png" width={1120} />
        </div>
      </div>
    </Ground>
  );
};

const OneOfOne = () => {
  const f = useCurrentFrame();
  const words = ["Cleaned.", "Checked.", "Graded."];
  return (
    <Ground>
      <div style={{ position: "absolute", left: 120, top: 0, bottom: 0, display: "flex", flexDirection: "column", justifyContent: "center", width: 600 }}>
        <Reveal at={0}><div style={{ font: `600 120px/1 ${pop}`, letterSpacing: "-0.05em", color: C.cream }}>One<br />of one.</div></Reveal>
        <div style={{ marginTop: 48 }}>
          {words.map((w, i) => (
            <Reveal key={w} at={30 + i * 14}><div style={{ font: `400 44px/1.5 ${pop}`, color: i === 2 ? C.sage : "rgba(247,248,242,0.62)" }}>{w}</div></Reveal>
          ))}
        </div>
        <Reveal at={80} style={{ marginTop: 40 }}><div style={{ font: `400 28px/1.5 ${pop}`, color: "rgba(247,248,242,0.5)", maxWidth: 520 }}>Every mark written down. Held for you the moment you order.</div></Reveal>
      </div>
      <div style={{ position: "absolute", right: -160, top: 160, transform: `scale(${1 + prog(f, 0, 240) * 0.05})`, transformOrigin: "0% 50%" }}>
        <Reveal at={6}><Laptop src="film_d_shop.png" width={1100} /></Reveal>
      </div>
    </Ground>
  );
};

const Ask = () => {
  const f = useCurrentFrame();
  const swap = prog(f, 95, 125);
  return (
    <Ground>
      <Glow color={C.olive} x="70%" y="50%" strength={0.4} size={1200} />
      <div style={{ position: "absolute", left: 140, top: 0, bottom: 0, display: "flex", flexDirection: "column", justifyContent: "center", width: 860 }}>
        <Reveal at={0}><div style={{ font: `600 104px/1.04 ${pop}`, letterSpacing: "-0.045em", color: C.cream }}>Ask anything<br />about a piece.</div></Reveal>
        <Reveal at={30} style={{ marginTop: 40 }}><div style={{ font: `400 38px/1.45 ${pop}`, color: "rgba(247,248,242,0.62)" }}>Answers come from that piece's own listing.</div></Reveal>
        <Reveal at={150} style={{ marginTop: 26 }}><div style={{ font: `400 38px/1.45 ${pop}`, color: C.sage }}>And when it doesn't know, it says so.</div></Reveal>
      </div>
      <div style={{ position: "absolute", right: 220, top: 90 }}>
        <Reveal at={10}>
          <div style={{ position: "relative" }}>
            <div style={{ opacity: 1 - swap }}><Phone src="film_m_item.png" /></div>
            <div style={{ position: "absolute", inset: 0, opacity: swap }}><Phone src="film_m_assist.png" /></div>
          </div>
        </Reveal>
      </div>
    </Ground>
  );
};

const Free = () => (
  <Ground light>
    <Reveal at={6}><div style={{ font: `800 320px/0.9 ${pop}`, letterSpacing: "-0.06em", color: C.dark, textAlign: "center" }}>Free.</div></Reveal>
    <Reveal at={30} style={{ marginTop: 24 }}><div style={{ font: `400 56px ${pop}`, letterSpacing: "-0.02em", color: C.dark, textAlign: "center" }}>Delivery in the <Ital color={C.clay}>Cape Town metro.</Ital></div></Reveal>
    <Reveal at={64} style={{ marginTop: 30 }}><div style={{ font: `400 32px ${pop}`, color: C.olive, textAlign: "center" }}>Couriers to the rest of South Africa. Returns within 30 days.</div></Reveal>
  </Ground>
);

const Checkout = () => (
  <Ground>
    <Glow color={C.sage} x="50%" y="100%" strength={0.18} size={1600} />
    <div style={{ position: "absolute", left: 160, top: 0, bottom: 0, display: "flex", flexDirection: "column", justifyContent: "center", width: 760 }}>
      <Reveal at={0}><div style={{ font: `600 96px/1.04 ${pop}`, letterSpacing: "-0.045em", color: C.cream }}>Checkout in<br />a few taps.</div></Reveal>
      <Reveal at={26} style={{ marginTop: 36 }}><div style={{ font: `400 36px/1.5 ${pop}`, color: "rgba(247,248,242,0.62)" }}>Four ways to receive it. We agree the day with you on WhatsApp.</div></Reveal>
    </div>
    <div style={{ position: "absolute", right: 260, top: 90 }}>
      <Reveal at={8}><Phone src="film_m_checkout.png" /></Reveal>
    </div>
  </Ground>
);

const Trust = () => {
  const lines: [string, string][] = [["No passwords.", "Sign in with a one-time link."], ["Nothing in the logs.", "Sign-in tokens never touch a server log."], ["Private by design.", "Customer emails are hashed before analytics."]];
  return (
    <Ground>
      {lines.map(([a, b], i) => (
        <Reveal key={a} at={i * 60} out={i < 2 ? i * 60 + 48 : undefined} style={{ position: "absolute" }}>
          <Big size={128}>{a}</Big>
          <div style={{ marginTop: 26 }}><Soft>{b}</Soft></div>
        </Reveal>
      ))}
    </Ground>
  );
};

const Proof = () => {
  const f = useCurrentFrame();
  const n = Math.round(interpolate(f, [10, 90], [0, 352], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease }));
  return (
    <Ground>
      <Glow color={C.olive} strength={0.3} />
      <Reveal at={0}><div style={{ font: `600 300px/1 ${pop}`, letterSpacing: "-0.06em", color: C.cream, textAlign: "center" }}>{n}</div></Reveal>
      <Reveal at={20} style={{ marginTop: 10 }}><Soft size={44}>automated tests.</Soft></Reveal>
      <Reveal at={70} style={{ marginTop: 50 }}><Big size={64}>Every rand and every piece <Ital>reconciles.</Ital></Big></Reveal>
    </Ground>
  );
};

const Phases = () => {
  const rows: [string, string, string, string][] = [
    ["Phase 2", "Built and tested.", "The shop, the assistant, checkout and sign-in.", C.sage],
    ["Phase 3", "Real shoppers, carefully.", "Fifty test users first. Agents that test us on slow networks and older phones.", C.cream],
    ["Phase 4", "The rest of the country.", "Johannesburg and national delivery at scale.", "rgba(247,248,242,0.5)"],
  ];
  return (
    <Ground>
      <div style={{ width: 1500 }}>
        {rows.map(([p, h, b, col], i) => (
          <Reveal key={p} at={i * 34} style={{ display: "flex", alignItems: "baseline", gap: 60, padding: "34px 0", borderTop: i ? "1px solid rgba(247,248,242,0.14)" : "none" }}>
            <div style={{ width: 260, font: `400 24px ${mono}`, letterSpacing: "0.2em", textTransform: "uppercase", color: C.sage }}>{p}</div>
            <div style={{ flex: 1 }}>
              <div style={{ font: `600 64px/1.1 ${pop}`, letterSpacing: "-0.04em", color: col }}>{h}</div>
              <div style={{ marginTop: 10, font: `400 30px/1.45 ${pop}`, color: "rgba(247,248,242,0.55)" }}>{b}</div>
            </div>
          </Reveal>
        ))}
        <Reveal at={120} style={{ marginTop: 50 }}><div style={{ font: `italic 300 44px ${ser}`, color: C.sand, textAlign: "center" }}>Built and tested. Not yet proven with real shoppers.</div></Reveal>
      </div>
    </Ground>
  );
};

const Close = () => (
  <Ground>
    <Glow color={C.olive} strength={0.28} />
    <Reveal at={6}><Img src={staticFile("wordmark-stacked-light.svg")} style={{ width: 300 }} /></Reveal>
    <Reveal at={30} style={{ marginTop: 60 }}><div style={{ font: `italic 300 54px/1.3 ${ser}`, color: C.cream, textAlign: "center", maxWidth: 1300 }}>Building systems that empower creators, homeowners, and learners.</div></Reveal>
    <Reveal at={54} style={{ marginTop: 40 }}><div style={{ font: `400 22px ${mono}`, letterSpacing: "0.3em", color: C.sage, textTransform: "uppercase" }}>2S Collection · Cape Town</div></Reveal>
  </Ground>
);

const T = 20;
const scenes: [React.FC, number][] = [[Open, 190], [Hero, 200], [OneOfOne, 220], [Ask, 260], [Free, 150], [Checkout, 170], [Trust, 200], [Proof, 170], [Phases, 230], [Close, 170]];
export const FILM_FRAMES = scenes.reduce((a, [, d]) => a + d, 0) - T * (scenes.length - 1);

export const Film = () => (
  <TransitionSeries>
    {scenes.flatMap(([S, d], i) => {
      const seq = <TransitionSeries.Sequence key={`s${i}`} durationInFrames={d}><S /></TransitionSeries.Sequence>;
      return i === scenes.length - 1 ? [seq] : [seq, <TransitionSeries.Transition key={`t${i}`} presentation={fade()} timing={linearTiming({ durationInFrames: T })} />];
    })}
  </TransitionSeries>
);
