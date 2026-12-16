import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig, Easing } from "remotion";
import { TransitionSeries, linearTiming } from "@remotion/transitions";
import { fade } from "@remotion/transitions/fade";
import { slide } from "@remotion/transitions/slide";
import { loadFont as loadPoppins } from "@remotion/google-fonts/Poppins";
import { loadFont as loadCormorant } from "@remotion/google-fonts/CormorantGaramond";
import { loadFont as loadPlex } from "@remotion/google-fonts/IBMPlexMono";

// Brand tokens from The Second Story Collective design system (Kamo Sitole and Thabang Kganana).
const C = { cream: "#F7F8F2", soft: "#EBEDDF", sage: "#BDC497", olive: "#576553", dark: "#333B30", clay: "#CC5833", ink: "#2a2e27", plum: "#573737", sand: "#d1be9c", white: "#ffffff" };
const pop = loadPoppins("normal", { weights: ["400", "700", "800"], subsets: ["latin"] }).fontFamily;
const ser = loadCormorant("italic", { weights: ["300"], subsets: ["latin"] }).fontFamily;
const mono = loadPlex("normal", { weights: ["400"], subsets: ["latin"] }).fontFamily;
const hairLight = "rgba(51,59,48,0.12)";
const hairDark = "rgba(247,248,242,0.2)";
const ease = Easing.bezier(0.22, 1, 0.36, 1);

// Small helpers ------------------------------------------------------------
const useIn = (delay = 0, dur = 24) => {
  const f = useCurrentFrame();
  return interpolate(f - delay, [0, dur], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });
};
const Rise: React.FC<{ delay?: number; children: React.ReactNode; style?: React.CSSProperties }> = ({ delay = 0, children, style }) => {
  const t = useIn(delay);
  return <div style={{ opacity: t, transform: `translateY(${(1 - t) * 40}px)`, ...style }}>{children}</div>;
};
const Label: React.FC<{ children: React.ReactNode; color?: string; style?: React.CSSProperties }> = ({ children, color = C.olive, style }) => (
  <div style={{ font: `400 20px ${mono}`, letterSpacing: "0.14em", textTransform: "uppercase", color, ...style }}>{children}</div>
);
const H: React.FC<{ children: React.ReactNode; color?: string; size?: number }> = ({ children, color = C.dark, size = 96 }) => (
  <div style={{ font: `800 ${size}px/1.02 ${pop}`, letterSpacing: "-0.04em", color }}>{children}</div>
);
const Serif: React.FC<{ children: React.ReactNode; color?: string }> = ({ children, color = C.clay }) => (
  <span style={{ font: `italic 300 1.1em ${ser}`, letterSpacing: 0, color }}>{children}</span>
);
const Pill: React.FC<{ children: React.ReactNode; bg: string; fg: string; style?: React.CSSProperties }> = ({ children, bg, fg, style }) => (
  <span style={{ display: "inline-flex", alignItems: "center", gap: 12, padding: "14px 26px", borderRadius: 99, background: bg, color: fg, font: `400 20px ${mono}`, letterSpacing: "0.1em", textTransform: "uppercase", ...style }}>{children}</span>
);

// The brand's cover band: slab with a dot grid, clay disc, sage pill, olive slab, sand pill.
const Band: React.FC<{ y?: number; delay?: number }> = ({ y = 0, delay = 0 }) => {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = (i: number) => spring({ frame: f - delay - i * 5, fps, config: { damping: 200 } });
  const dots = [];
  for (let r = 0; r < 3; r++) for (let c = 0; c < 9; c++) dots.push(<circle key={`${r}-${c}`} cx={56 + c * 48} cy={40 + r * 48} r={12} fill={C.cream} />);
  return (
    <svg width={1920} height={216} viewBox="0 0 1920 216" style={{ position: "absolute", left: 0, top: y }}>
      <g transform={`translate(${(1 - s(0)) * -700} 0)`}><rect x={-80} y={-80} width={600} height={296} rx={80} fill={C.dark} /><g>{dots}</g></g>
      <circle cx={660} cy={108} r={108} fill={C.clay} transform={`translate(0 ${(1 - s(1)) * -300})`} />
      <rect x={820} y={28} width={420} height={160} rx={80} fill={C.sage} transform={`translate(0 ${(1 - s(2)) * 300})`} />
      <rect x={1272} y={-44} width={300} height={260} rx={44} fill={C.olive} transform={`translate(0 ${(1 - s(3)) * -300})`} />
      <rect x={1620} y={28} width={400} height={160} rx={80} fill={C.sand} transform={`translate(${(1 - s(4)) * 600} 0)`} />
    </svg>
  );
};

// A browser frame for real screenshots, with a slow push-in.
const Screen: React.FC<{ src: string; from?: number; to?: number; panY?: [number, number]; width?: number; delay?: number }> = ({ src, from = 1, to = 1.06, panY = [0, 0], width = 1240, delay = 0 }) => {
  const f = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const t = interpolate(f, [0, durationInFrames], [0, 1], { extrapolateRight: "clamp" });
  const enter = useIn(delay, 30);
  const h = width * (900 / 1440);
  return (
    <div style={{ width, borderRadius: 32, overflow: "hidden", border: `1px solid ${hairLight}`, background: C.white, opacity: enter, transform: `translateY(${(1 - enter) * 60}px)` }}>
      <div style={{ height: 44, display: "flex", alignItems: "center", gap: 10, padding: "0 20px", borderBottom: `1px solid ${hairLight}`, background: C.soft }}>
        {[C.clay, C.sage, C.olive].map((c) => <span key={c} style={{ width: 14, height: 14, borderRadius: 99, background: c }} />)}
        <span style={{ marginLeft: 16, font: `400 16px ${mono}`, color: C.olive, letterSpacing: "0.06em" }}>localhost · 2S Collection</span>
      </div>
      <div style={{ height: h, overflow: "hidden" }}>
        <Img src={staticFile(src)} style={{ width: "100%", transformOrigin: "50% 30%", transform: `scale(${from + (to - from) * t}) translateY(${-(panY[0] + (panY[1] - panY[0]) * t)}px)` }} />
      </div>
    </div>
  );
};

const Corner: React.FC<{ dark?: boolean }> = ({ dark }) => (
  <div style={{ position: "absolute", right: 64, bottom: 48 }}>
    <Pill bg={dark ? "rgba(247,248,242,0.07)" : C.soft} fg={dark ? C.sage : C.dark} style={{ fontSize: 16, padding: "10px 20px", border: `1px solid ${dark ? hairDark : hairLight}` }}>Prototype · sample data</Pill>
  </div>
);
const Page: React.FC<{ dark?: boolean; children: React.ReactNode }> = ({ dark, children }) => (
  <AbsoluteFill style={{ background: dark ? C.dark : C.cream, color: dark ? C.cream : C.ink, fontFamily: pop }}>
    {children}
    <Corner dark={dark} />
  </AbsoluteFill>
);

// Scenes ---------------------------------------------------------------------
const Cover = () => (
  <Page>
    <Band y={0} />
    <div style={{ position: "absolute", left: 120, top: 340 }}>
      <Rise delay={14}><Label>2S Collection · Cape Town · online only</Label></Rise>
      <Rise delay={20} style={{ marginTop: 24 }}><H size={150}>Pre-loved pieces,</H></Rise>
      <Rise delay={28}><H size={150}><Serif>graded honestly.</Serif></H></Rise>
      <Rise delay={40} style={{ marginTop: 40, font: `400 34px/1.5 ${pop}`, color: C.olive, maxWidth: 1200 }}>A shop from The Second Story Collective. Every item is one of one, and its own marks are written down.</Rise>
    </div>
  </Page>
);

const Trust = () => {
  const qs = ["Is it really in that condition?", "Is it still available?", "Who answers when I ask?"];
  return (
    <Page dark>
      <div style={{ position: "absolute", left: 120, top: 180, right: 120 }}>
        <Rise><Label color={C.sage}>The problem</Label></Rise>
        <Rise delay={6} style={{ marginTop: 24 }}><H color={C.cream} size={104}>Buying second-hand online <Serif color={C.sage}>is a trust problem.</Serif></H></Rise>
        <div style={{ display: "flex", gap: 28, marginTop: 80 }}>
          {qs.map((q, i) => (
            <Rise key={q} delay={30 + i * 12} style={{ flex: 1 }}>
              <div style={{ borderRadius: 40, border: `1px solid ${hairDark}`, background: "rgba(247,248,242,0.07)", padding: "40px 44px", font: `700 38px/1.3 ${pop}`, letterSpacing: "-0.02em", minHeight: 220 }}>{q}</div>
            </Rise>
          ))}
        </div>
      </div>
    </Page>
  );
};

const Caption: React.FC<{ label: string; title: React.ReactNode; body: string; delay?: number }> = ({ label, title, body, delay = 0 }) => (
  <div style={{ width: 520 }}>
    <Rise delay={delay}><Label>{label}</Label></Rise>
    <Rise delay={delay + 6} style={{ marginTop: 20 }}><H size={68}>{title}</H></Rise>
    <Rise delay={delay + 14} style={{ marginTop: 28, font: `400 28px/1.55 ${pop}`, color: C.ink }}>{body}</Rise>
  </div>
);

const Shop = () => {
  const f = useCurrentFrame();
  const which = f < 80 ? "home.png" : f < 160 ? "shop.png" : "item.png";
  return (
    <Page>
      <div style={{ position: "absolute", left: 120, top: 250 }}>
        <Caption label="The shop" title={<>One of one, <Serif>graded A or B.</Serif></>} body="Each piece is cleaned, checked and graded. When someone orders it, it is held for them and nobody else can buy it." />
      </div>
      <div style={{ position: "absolute", right: 100, top: 150 }}>
        <Screen key={which} src={which} to={1.08} width={1120} />
      </div>
    </Page>
  );
};

const Bubble: React.FC<{ me?: boolean; text: string; delay: number; meta?: string; hand?: boolean }> = ({ me, text, delay, meta, hand }) => {
  const f = useCurrentFrame();
  const t = useIn(delay, 18);
  const typed = me ? text : text.slice(0, Math.max(0, Math.floor((f - delay) * 5)));
  if (f < delay) return null;
  return (
    <div style={{ alignSelf: me ? "flex-end" : "flex-start", maxWidth: 820, opacity: t, transform: `translateY(${(1 - t) * 20}px)` }}>
      <div style={{ padding: "20px 28px", borderRadius: 32, background: me ? C.dark : C.white, color: me ? C.cream : C.ink, border: me ? "none" : `1px solid ${hairLight}`, font: `400 25px/1.5 ${pop}` }}>{typed}</div>
      {meta && <div style={{ display: "flex", gap: 10, marginTop: 10 }}>{meta.split("|").map((m) => <Pill key={m} bg={hand ? C.plum : C.soft} fg={hand ? C.sand : C.dark} style={{ fontSize: 14, padding: "7px 14px" }}>{m}</Pill>)}</div>}
    </div>
  );
};

const Assistant = () => (
  <Page>
    <div style={{ position: "absolute", left: 120, top: 250 }}>
      <Caption label="The assistant" title={<>Answers from the listing. <Serif>Never a guess.</Serif></>} body="Stock, price and condition come from that piece's record. Policies come from one facts file. When the answer isn't there, it hands over to a person." />
    </div>
    <div style={{ position: "absolute", right: 120, top: 110, width: 900, display: "flex", flexDirection: "column", gap: 22 }}>
      <Bubble me text="Any marks on the microwave?" delay={10} />
      <Bubble text="Grade B (Good). What we noted on this piece: minor cosmetic marks on the door. Tested: heats evenly, turntable and timer work. It carries our 6-month technical warranty." delay={26} meta="Listing|Grading" />
      <Bubble me text="Is the toaster new?" delay={110} />
      <Bubble text="No, it's pre-loved. Grade A (Pristine): like new, crumb tray cleaned, all settings tested." delay={126} meta="Listing|Grading" />
      <Bubble me text="What are your opening hours?" delay={190} />
      <Bubble text="I'm not sure, and I'd rather not guess. Please ask our team directly; they'll help." delay={206} meta="Handed to a person" hand />
    </div>
  </Page>
);

const Checkout = () => {
  const opts: [string, string, string][] = [["PAXI", "7 to 9 days", "R60"], ["Postnet", "2 to 3 days", "R100"], ["The Courier Guy", "door to door", "R120"], ["Cape Town hand delivery", "within 7 days", "Free"]];
  return (
    <Page>
      <div style={{ position: "absolute", left: 120, top: 110 }}>
        <Rise><Label>Checkout and delivery</Label></Rise>
        <Rise delay={6} style={{ marginTop: 20, width: 980 }}><H size={76}>Free in the Cape Town metro. <Serif>Couriers everywhere else.</Serif></H></Rise>
        <div style={{ display: "flex", flexDirection: "column", gap: 16, marginTop: 40, width: 980 }}>
          {opts.map(([n, eta, fee], i) => {
            const hi = fee === "Free";
            return (
              <Rise key={n} delay={24 + i * 10}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "24px 36px", borderRadius: 99, background: hi ? C.dark : C.white, color: hi ? C.cream : C.ink, border: hi ? "none" : `1px solid ${hairLight}` }}>
                  <span style={{ font: `700 32px ${pop}`, letterSpacing: "-0.02em" }}>{n}</span>
                  <span style={{ display: "flex", gap: 36, alignItems: "center" }}>
                    <span style={{ font: `400 20px ${mono}`, letterSpacing: "0.1em", textTransform: "uppercase", color: hi ? C.sage : C.olive }}>{eta}</span>
                    <span style={{ font: `800 34px ${pop}` }}>{fee}</span>
                  </span>
                </div>
              </Rise>
            );
          })}
        </div>
        <Rise delay={80} style={{ marginTop: 32, font: `400 30px/1.5 ${pop}`, color: C.olive }}>Returns within 30 days. Your order number is your receipt.</Rise>
      </div>
      <div style={{ position: "absolute", right: 90, top: 300, transform: "rotate(-2deg)" }}>
        <Screen src="checkout2.png" width={660} to={1.04} delay={10} />
      </div>
    </Page>
  );
};

const Ledger = () => {
  const f = useCurrentFrame();
  const checks = ["L1  total = subtotal + delivery", "L2  subtotal = sum of the item prices", "L3  a piece is held by at most one live order", "L4  at most one successful payment per order", "L5  paid cents = total x 100", "L9  every order event matches its order", "L10  available + held + sold = stock"];
  const tests = Math.round(interpolate(f, [20, 120], [0, 352], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease }));
  return (
    <Page dark>
      <div style={{ position: "absolute", left: 120, top: 170 }}>
        <Rise><Label color={C.sage}>The ledger</Label></Rise>
        <Rise delay={6} style={{ marginTop: 20 }}><H color={C.cream} size={92}>Every rand and every piece <Serif color={C.sage}>reconciles.</Serif></H></Rise>
        <Rise delay={20} style={{ marginTop: 80 }}>
          <div style={{ font: `800 220px/1 ${pop}`, letterSpacing: "-0.05em", color: C.cream }}>{tests}</div>
          <Label color={C.sage} style={{ marginTop: 16 }}>automated tests pass</Label>
        </Rise>
      </div>
      <div style={{ position: "absolute", right: 120, top: 400, width: 820, display: "flex", flexDirection: "column", gap: 14 }}>
        {checks.map((c, i) => (
          <Rise key={c} delay={30 + i * 9}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "16px 28px", borderRadius: 99, border: `1px solid ${hairDark}`, background: "rgba(247,248,242,0.07)" }}>
              <span style={{ font: `400 22px ${mono}`, color: C.cream }}>{c}</span>
              <Pill bg={C.sage} fg={C.dark} style={{ fontSize: 15, padding: "6px 14px" }}>Pass</Pill>
            </div>
          </Rise>
        ))}
      </div>
    </Page>
  );
};

const Safety = () => {
  const cards: [string, string][] = [
    ["No passwords", "Shoppers sign in with a one-time email link. It works once, for 15 minutes."],
    ["Nothing in the logs", "The sign-in token never reaches a server log. Alerts carry order numbers, never names."],
    ["Privacy by design", "Customer emails are hashed with a secret key before any analytics. Built to POPIA."],
  ];
  return (
    <Page>
      <div style={{ position: "absolute", left: 120, top: 170, right: 120 }}>
        <Rise><Label>Security and privacy</Label></Rise>
        <Rise delay={6} style={{ marginTop: 20 }}><H size={92}>Built to be trusted <Serif>before it's busy.</Serif></H></Rise>
        <div style={{ display: "flex", gap: 28, marginTop: 80 }}>
          {cards.map(([t, b], i) => (
            <Rise key={t} delay={24 + i * 12} style={{ flex: 1 }}>
              <div style={{ background: C.white, borderRadius: 40, border: `1px solid ${hairLight}`, padding: 48, minHeight: 360 }}>
                <div style={{ width: 72, height: 72, borderRadius: 99, background: [C.clay, C.sage, C.olive][i], marginBottom: 32 }} />
                <div style={{ font: `700 42px/1.2 ${pop}`, letterSpacing: "-0.02em", color: C.dark }}>{t}</div>
                <div style={{ font: `400 26px/1.55 ${pop}`, marginTop: 16 }}>{b}</div>
              </div>
            </Rise>
          ))}
        </div>
      </div>
    </Page>
  );
};

const Roadmap = () => {
  const rows: [string, string, string, string, string][] = [
    ["Phase 2", "Closed", "Shop, assistant, checkout, sign-in and ledger, tested end to end.", C.sage, C.dark],
    ["Phase 3", "Next", "Operator agreements first. Then 50 test users, and agents that test our own site on slow networks and low-end phones.", C.clay, C.white],
    ["Phase 4", "Later", "Johannesburg and national delivery at scale, live payments, hosting.", C.soft, C.dark],
  ];
  return (
    <Page>
      <div style={{ position: "absolute", left: 120, top: 170, right: 120 }}>
        <Rise><Label>Where this stands</Label></Rise>
        <Rise delay={6} style={{ marginTop: 20 }}><H size={92}>Built and tested. <Serif>Not yet proven with real shoppers.</Serif></H></Rise>
        <div style={{ display: "flex", flexDirection: "column", gap: 22, marginTop: 72 }}>
          {rows.map(([p, s, b, bg, fg], i) => (
            <Rise key={p} delay={24 + i * 12}>
              <div style={{ display: "flex", alignItems: "center", gap: 40, padding: "30px 40px", borderRadius: 40, background: C.white, border: `1px solid ${hairLight}` }}>
                <span style={{ font: `800 44px ${pop}`, letterSpacing: "-0.03em", color: C.dark, width: 240 }}>{p}</span>
                <Pill bg={bg} fg={fg} style={{ width: 170, justifyContent: "center" }}>{s}</Pill>
                <span style={{ font: `400 28px/1.45 ${pop}`, flex: 1 }}>{b}</span>
              </div>
            </Rise>
          ))}
        </div>
      </div>
    </Page>
  );
};

const End = () => (
  <Page dark>
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", textAlign: "center" }}>
      <Rise><Img src={staticFile("wordmark-stacked-light.svg")} style={{ width: 360 }} /></Rise>
      <Rise delay={16} style={{ marginTop: 56, font: `italic 300 56px/1.3 ${ser}`, color: C.cream, maxWidth: 1300 }}>Building systems that empower creators, homeowners, and learners.</Rise>
      <Rise delay={30} style={{ marginTop: 48, display: "flex", gap: 16, justifyContent: "center" }}>
        <Pill bg={C.plum} fg={C.sand}>Kamo Sitole · design</Pill>
        <Pill bg={C.cream} fg={C.dark}>Thabang Kganana · engineering</Pill>
      </Rise>
      <Rise delay={40} style={{ marginTop: 40 }}><Label color={C.sage}>Cape Town, South Africa</Label></Rise>
    </AbsoluteFill>
  </Page>
);

// Timeline ---------------------------------------------------------------------
const T = 15;
const scenes: [React.FC, number][] = [[Cover, 150], [Trust, 150], [Shop, 240], [Assistant, 300], [Checkout, 210], [Ledger, 210], [Safety, 180], [Roadmap, 180], [End, 165]];
export const DEMO_FRAMES = scenes.reduce((a, [, d]) => a + d, 0) - T * (scenes.length - 1);

export const Demo = () => (
  <TransitionSeries>
    {scenes.flatMap(([S, d], i) => {
      const seq = <TransitionSeries.Sequence key={`s${i}`} durationInFrames={d}><S /></TransitionSeries.Sequence>;
      if (i === scenes.length - 1) return [seq];
      const pres = i % 2 === 0 ? slide({ direction: "from-right" }) : fade();
      return [seq, <TransitionSeries.Transition key={`t${i}`} presentation={pres} timing={linearTiming({ durationInFrames: T })} />];
    })}
  </TransitionSeries>
);
