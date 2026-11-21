import React from 'react';
import {AbsoluteFill, Easing, Sequence, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {SceneCtx, clamp, rgba, useT} from './anim';
import {BODY} from './fonts';
import type {Chunk, Palette, Scene, VideoProps} from './types';
import {Grain} from './visuals/Backdrop';
import {SceneBackdrop, SceneContent, SceneShade} from './visuals/Layouts';

// Default; nilai sebenarnya dikirim Python (props.timing) supaya klip animasi FFmpeg pas panjangnya.
let TRANS = 14; // durasi transisi antar scene (frame)
let LEAD = 6; // transisi mulai sedikit sebelum suara scene berikutnya
const CAPTION_TOP = 1210; // caption di sepertiga bawah, di atas area UI Reels/TikTok

type Kind = 'none' | 'circle' | 'wipe' | 'fade' | 'slide' | 'zoom';
const KINDS: Kind[] = ['circle', 'wipe', 'zoom', 'slide', 'fade'];

/** Efek masuk scene (menimpa scene sebelumnya). */
const Enter: React.FC<{kind: Kind; children: React.ReactNode}> = ({kind, children}) => {
	const frame = useCurrentFrame();
	const p = interpolate(frame, [0, TRANS], [0, 1], {...clamp, easing: Easing.inOut(Easing.cubic)});
	let style: React.CSSProperties = {};
	switch (kind) {
		case 'circle':
			style = {clipPath: `circle(${p * 120}% at 50% 42%)`};
			break;
		case 'wipe':
			style = {clipPath: `inset(${(1 - p) * 100}% 0 0 0)`};
			break;
		case 'zoom':
			style = {opacity: p, transform: `scale(${1.25 - 0.25 * p})`};
			break;
		case 'slide':
			style = {transform: `translateX(${(1 - p) * 100}%)`};
			break;
		case 'fade':
			style = {opacity: p, transform: `scale(${1.06 - 0.06 * p})`};
			break;
		default:
			style = {opacity: interpolate(frame, [0, 8], [0, 1], clamp)};
	}
	return <AbsoluteFill style={style}>{children}</AbsoluteFill>;
};

// ------------------------------------------------------------------ caption
const CaptionWord: React.FC<{w: Chunk['words'][number]; t: number; palette: Palette}> = ({w, t, palette}) => {
	const {fps} = useVideoConfig();
	const s = spring({frame: Math.round((t - w.start + 0.05) * fps), fps, config: {damping: 15, stiffness: 210, mass: 0.55}});
	const bar = spring({frame: Math.round((t - w.start - 0.04) * fps), fps, config: {damping: 20, stiffness: 140}});
	const visible = t >= w.start - 0.05;
	return (
		<span style={{display: 'inline-block', overflow: 'hidden', padding: '0 6px 16px', margin: '0 -6px -16px'}}>
			<span
				style={{
					position: 'relative',
					display: 'inline-block',
					fontFamily: BODY,
					fontWeight: 800,
					fontSize: 76,
					lineHeight: 1.14,
					letterSpacing: -0.5,
					color: w.hl ? palette.highlight : '#ffffff',
					textShadow: '0 4px 26px rgba(0,0,0,0.6), 0 2px 4px rgba(0,0,0,0.35)',
					// 140%: cukup jauh supaya ujung huruf tidak mengintip di padding bawah masker
					transform: `translateY(${visible ? (1 - s) * 140 : 140}%)`,
				}}
			>
				{w.text}
				{w.hl ? (
					<span
						style={{
							position: 'absolute',
							left: 2,
							right: 2,
							bottom: -4,
							height: 10,
							borderRadius: 6,
							background: palette.accent,
							transform: `scaleX(${visible ? bar : 0})`,
							transformOrigin: 'left center',
						}}
					/>
				) : null}
			</span>
		</span>
	);
};

const Captions: React.FC<{chunks: Chunk[]; palette: Palette}> = ({chunks, palette}) => {
	const t = useT();
	let chunk: Chunk | null = null;
	for (const c of chunks) if (t >= c.start - 0.05) chunk = c;
	if (!chunk) return null;
	return (
		<div
			style={{
				position: 'absolute',
				top: CAPTION_TOP,
				left: 80,
				right: 80,
				display: 'flex',
				flexWrap: 'wrap',
				justifyContent: 'center',
				columnGap: 22,
				rowGap: 4,
			}}
		>
			{chunk.words.map((w, i) => (
				<CaptionWord key={`${chunk!.start}-${i}`} w={w} t={t} palette={palette} />
			))}
		</div>
	);
};

// ------------------------------------------------------------------ elemen global
// (Tanpa garis progress per scene, sesuai permintaan: hanya nama brand di pojok atas.)
const Brand: React.FC<{brand: string; palette: Palette}> = ({brand, palette}) =>
	brand ? (
		<div
			style={{
				position: 'absolute',
				top: 110,
				left: 60,
				display: 'flex',
				alignItems: 'center',
				gap: 12,
				fontFamily: BODY,
				fontWeight: 700,
				fontSize: 30,
				color: 'rgba(255,255,255,0.92)',
				textShadow: '0 2px 12px rgba(0,0,0,0.5)',
			}}
		>
			<span style={{width: 14, height: 14, borderRadius: '50%', background: palette.accent, boxShadow: `0 0 18px ${palette.accent}`}} />
			{brand}
		</div>
	) : null;

const SceneView: React.FC<{scene: Scene; props: VideoProps}> = ({scene, props}) => (
	<AbsoluteFill>
		<SceneBackdrop scene={scene} palette={props.palette} />
		<SceneShade scene={scene} palette={props.palette} />
		<SceneContent scene={scene} palette={props.palette} brand={props.brand} />
		<Captions chunks={scene.chunks} palette={props.palette} />
	</AbsoluteFill>
);

export const Main: React.FC<VideoProps> = (props) => {
	const {fps, durationInFrames} = useVideoConfig();
	const frame = useCurrentFrame();
	const endFade = interpolate(frame, [durationInFrames - 10, durationInFrames - 1], [0, 1], clamp);
	TRANS = props.timing?.trans ?? 14;
	LEAD = props.timing?.lead ?? 6;
	return (
		<AbsoluteFill style={{background: props.palette.bg, fontFamily: BODY}}>
			{props.scenes.map((scene, i) => {
				const audioStart = Math.round(scene.start * fps);
				const from = i === 0 ? 0 : Math.max(0, audioStart - LEAD);
				const next = props.scenes[i + 1];
				const until = next ? Math.max(Math.round(next.start * fps) - LEAD + TRANS, from + 1) : durationInFrames;
				const frames = Math.max(1, until - from);
				const kind: Kind = i === 0 ? 'none' : KINDS[(i - 1) % KINDS.length];
				return (
					<Sequence key={i} from={from} durationInFrames={frames} name={`Scene ${i + 1}: ${scene.layout}`}>
						<SceneCtx.Provider value={{offset: audioStart - from, frames, index: i, duration: scene.duration}}>
							<Enter kind={kind}>
								<SceneView scene={scene} props={props} />
							</Enter>
						</SceneCtx.Provider>
					</Sequence>
				);
			})}
			<Grain />
			<AbsoluteFill style={{background: `linear-gradient(180deg, ${rgba('#000000', 0.38)} 0%, transparent 13%)`}} />
			<Brand brand={props.brand} palette={props.palette} />
			<AbsoluteFill style={{background: props.palette.bg, opacity: endFade}} />
		</AbsoluteFill>
	);
};
