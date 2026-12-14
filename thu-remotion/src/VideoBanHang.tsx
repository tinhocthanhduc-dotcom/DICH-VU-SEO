// Mẫu video bán hàng dọc 9:16 cho Thành Đức (bản thử việc #8).
// Theo chuẩn dựng trong skill video-thanh-duc: cắt thẳng hoặc mờ chéo ≤0,3 giây, không xoay/lật/zoom mạnh,
// chữ trong vùng an toàn (cách mép trên ~15%, mép dưới ~20%), cảnh cuối có Zalo + web đứng ≥2 giây.
import React, {useEffect, useState} from 'react';
import {
  AbsoluteFill,
  Audio,
  Img,
  OffthreadVideo,
  continueRender,
  delayRender,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {TransitionSeries, linearTiming} from '@remotion/transitions';
import {fade} from '@remotion/transitions/fade';
import type {Clip, VideoProps} from './types';

export const FPS = 30;
const FADE = 9; // 0,3 giây
const HOOK = 3 * FPS;
const W = 1080;
const H = 1920;

const src = (s: string) => (/^https?:\/\//.test(s) ? s : staticFile(s));
const endFrames = (p: VideoProps) => Math.round((p.endSeconds ?? 3) * FPS);
const fadeOn = (p: VideoProps) => p.transition !== 'cut';

export const totalFrames = (p: VideoProps): number => {
  const clips = p.clips.reduce((n, c) => n + Math.round(c.len * FPS), 0);
  const cuts = fadeOn(p) ? p.clips.length * FADE : 0; // n clip + cảnh cuối → n chỗ chuyển
  return Math.max(1, clips + endFrames(p) - cuts);
};

// ---------- Font Be Vietnam Pro (có dấu, cùng font với bản ffmpeg) ----------
const FONTS: [string, string][] = [
  ['400', 'fonts/BeVietnamPro-Regular.ttf'],
  ['700', 'fonts/BeVietnamPro-Bold.ttf'],
  ['800', 'fonts/BeVietnamPro-ExtraBold.ttf'],
];
const useFonts = () => {
  const [handle] = useState(() => delayRender('Tải font Be Vietnam Pro'));
  useEffect(() => {
    Promise.all(
      FONTS.map(([w, f]) => {
        const face = new FontFace('BVP', `url(${staticFile(f)})`, {weight: w});
        document.fonts.add(face);
        return face.load();
      }),
    ).then(() => continueRender(handle));
  }, [handle]);
};
const FONT = 'BVP, sans-serif';

// ---------- Từng phần ----------
const LogoBadge: React.FC<{logo: string}> = ({logo}) => (
  <div
    style={{
      position: 'absolute', left: 48, top: 110, background: 'rgba(255,255,255,0.94)', borderRadius: 22,
      padding: 12, boxShadow: '0 6px 18px rgba(0,0,0,0.25)',
    }}
  >
    <Img src={staticFile(logo)} style={{height: 118, display: 'block'}} />
  </div>
);

const Hook: React.FC<{text: string; red: string}> = ({text, red}) => {
  const f = useCurrentFrame();
  const {fps} = useVideoConfig();
  if (f >= HOOK) return null;
  const pop = spring({frame: f, fps, config: {damping: 14, stiffness: 160}});
  const out = interpolate(f, [HOOK - 8, HOOK], [1, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
  return (
    <div style={{position: 'absolute', top: 330, left: 60, right: 140, display: 'flex', justifyContent: 'center'}}>
      <div
        style={{
          background: red, color: 'white', fontFamily: FONT, fontWeight: 800, fontSize: 76, lineHeight: 1.18,
          padding: '22px 34px', borderRadius: 26, textAlign: 'center', boxShadow: '0 10px 30px rgba(0,0,0,0.35)',
          transform: `scale(${0.6 + 0.4 * pop}) rotate(${(1 - pop) * -3}deg)`, opacity: pop * out,
        }}
      >
        {text}
      </div>
    </div>
  );
};

// Phụ đề hiện dần từng chữ (giống phụ đề tự động TikTok), khung giữ nguyên kích thước nên không nhảy.
const Caption: React.FC<{text: string; len: number; red: string}> = ({text, len, red}) => {
  const f = useCurrentFrame();
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return null;
  const span = Math.min(len * FPS * 0.7, words.length * 9);
  const shown = interpolate(f, [4, 4 + span], [0, words.length], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
  const boxIn = interpolate(f, [0, 6], [0, 1], {extrapolateRight: 'clamp'});
  return (
    <div style={{position: 'absolute', bottom: 400, left: 50, right: 150, display: 'flex', justifyContent: 'center'}}>
      <div
        style={{
          background: 'rgba(0,0,0,0.62)', borderRadius: 22, padding: '16px 26px', textAlign: 'center',
          fontFamily: FONT, fontWeight: 700, fontSize: 56, lineHeight: 1.28, color: 'white', opacity: boxIn,
          transform: `translateY(${(1 - boxIn) * 30}px)`,
        }}
      >
        {words.map((w, i) => {
          const k = Math.max(0, Math.min(1, shown - i));
          const current = shown > i && shown < i + 1.6;
          return (
            <span
              key={i}
              style={{
                opacity: k, display: 'inline-block', marginRight: 14,
                transform: `translateY(${(1 - k) * 14}px)`, color: current ? '#FFE14D' : 'white',
              }}
            >
              {w}
            </span>
          );
        })}
      </div>
    </div>
  );
};

const PriceTag: React.FC<{name: string; price?: string; note?: string; red: string; navy: string}> = ({
  name, price, note, red, navy,
}) => {
  const f = useCurrentFrame();
  const {fps} = useVideoConfig();
  const s = spring({frame: f - 6, fps, config: {damping: 16}});
  return (
    <div
      style={{
        position: 'absolute', top: 330, right: 140, transform: `translateX(${(1 - s) * 700}px)`,
        fontFamily: FONT, color: 'white', textAlign: 'right',
      }}
    >
      <div style={{background: navy, padding: '14px 26px', borderRadius: '22px 22px 0 22px', fontWeight: 700, fontSize: 46}}>
        {name}
      </div>
      {price ? (
        <div
          style={{
            display: 'inline-block', background: red, padding: '10px 26px', borderRadius: '0 0 22px 22px',
            fontWeight: 800, fontSize: 72, boxShadow: '0 10px 26px rgba(0,0,0,0.35)',
          }}
        >
          {price}
        </div>
      ) : null}
      {note ? (
        <div style={{fontSize: 34, fontWeight: 700, marginTop: 10, textShadow: '0 2px 8px rgba(0,0,0,0.8)'}}>{note}</div>
      ) : null}
    </div>
  );
};

const ClipScene: React.FC<{clip: Clip; index: number; p: VideoProps}> = ({clip, index, p}) => {
  const f = useCurrentFrame();
  const frames = Math.round(clip.len * FPS);
  const zoom = interpolate(f, [0, frames], [1, 1.03]); // đẩy nhẹ, không zoom mạnh
  const trim = Math.round(clip.start * FPS);
  const productAt = p.product ? (p.product.showInClip ?? p.clips.length - 1) : -1;
  return (
    <AbsoluteFill style={{backgroundColor: '#000'}}>
      {/* Nền: chính clip, dựng ở 1/4 kích thước rồi phóng to + làm mờ (rẻ CPU), để clip quay ngang vẫn đầy khung */}
      <div style={{position: 'absolute', left: 0, top: 0, width: W / 4, height: H / 4, transform: 'scale(4)', transformOrigin: '0 0'}}>
        <OffthreadVideo
          src={src(clip.src)} trimBefore={trim} muted
          style={{width: '100%', height: '100%', objectFit: 'cover', filter: 'blur(7px) brightness(0.6)'}}
        />
      </div>
      <AbsoluteFill style={{transform: `scale(${zoom})`}}>
        <OffthreadVideo
          src={src(clip.src)} trimBefore={trim} volume={p.keepSound ? 1 : 0}
          style={{width: '100%', height: '100%', objectFit: 'contain'}}
        />
      </AbsoluteFill>
      <LogoBadge logo={p.logo} />
      {index === 0 && p.hook ? <Hook text={p.hook} red={p.brand.red} /> : null}
      {index === productAt && p.product ? (
        <PriceTag name={p.product.name} price={p.product.price} note={p.product.note} red={p.brand.red} navy={p.brand.navy} />
      ) : null}
      <Caption text={clip.text} len={clip.len} red={p.brand.red} />
    </AbsoluteFill>
  );
};

const EndCard: React.FC<{p: VideoProps}> = ({p}) => {
  const f = useCurrentFrame();
  const {fps} = useVideoConfig();
  const at = (d: number) => spring({frame: f - d, fps, config: {damping: 13}});
  const pulse = 1 + 0.04 * Math.sin((f / fps) * Math.PI * 2.2);
  const up = (d: number) => ({opacity: at(d), transform: `translateY(${(1 - at(d)) * 50}px)`});
  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at 50% 35%, #1d3f6e 0%, ${p.brand.navy} 60%)`,
        fontFamily: FONT, color: 'white', alignItems: 'center', paddingTop: 300,
      }}
    >
      <div style={{background: 'white', borderRadius: 36, padding: 26, transform: `scale(${at(0)})`, boxShadow: '0 16px 40px rgba(0,0,0,0.35)'}}>
        <Img src={staticFile(p.logo)} style={{height: 300, display: 'block'}} />
      </div>
      <div style={{...up(5), fontWeight: 800, fontSize: 70, marginTop: 50, letterSpacing: 2}}>{p.brand.name}</div>
      <div style={{...up(8), fontWeight: 400, fontSize: 38, opacity: 0.85 * at(8), marginTop: 6}}>{p.brand.tagline}</div>
      <div
        style={{
          ...up(11), background: p.brand.red, borderRadius: 26, padding: '18px 34px', fontWeight: 700, fontSize: 56,
          marginTop: 56, maxWidth: 860, textAlign: 'center', lineHeight: 1.2,
        }}
      >
        {p.cta}
      </div>
      <div style={{...up(15), marginTop: 56, fontSize: 40, fontWeight: 700, color: '#9fd8ff'}}>Gọi / Nhắn Zalo</div>
      <div style={{opacity: at(15), transform: `scale(${pulse * at(15)})`, fontWeight: 800, fontSize: 112, marginTop: 4, letterSpacing: 2}}>
        {p.phone}
      </div>
      <div style={{...up(19), fontSize: 46, marginTop: 18, opacity: 0.9 * at(19)}}>{p.web}</div>
    </AbsoluteFill>
  );
};

export const VideoBanHang: React.FC<VideoProps> = (p) => {
  useFonts();
  const t = linearTiming({durationInFrames: FADE});
  const total = totalFrames(p);
  const items: React.ReactNode[] = [];
  p.clips.forEach((c, i) => {
    items.push(
      <TransitionSeries.Sequence key={`c${i}`} durationInFrames={Math.round(c.len * FPS)}>
        <ClipScene clip={c} index={i} p={p} />
      </TransitionSeries.Sequence>,
    );
    if (fadeOn(p)) items.push(<TransitionSeries.Transition key={`t${i}`} presentation={fade()} timing={t} />);
  });
  items.push(
    <TransitionSeries.Sequence key="end" durationInFrames={endFrames(p)}>
      <EndCard p={p} />
    </TransitionSeries.Sequence>,
  );
  const vol = p.musicVolume ?? 0.12;
  return (
    <AbsoluteFill style={{backgroundColor: 'black'}}>
      <TransitionSeries>{items}</TransitionSeries>
      {p.music ? (
        <Audio
          src={src(p.music)} loop
          volume={(fr) => interpolate(fr, [0, 15, total - 30, total], [0, vol, vol, 0], {extrapolateRight: 'clamp'})}
        />
      ) : null}
    </AbsoluteFill>
  );
};
