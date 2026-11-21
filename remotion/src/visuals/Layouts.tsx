import React from 'react';
import type {CSSProperties} from 'react';
import {AbsoluteFill, OffthreadVideo, interpolate, staticFile, useVideoConfig} from 'remotion';
import {clamp, ease, fitBox, ink, rgba, springAt, useScene, useT} from '../anim';
import {BODY, DISPLAY} from '../fonts';
import type {Asset, Palette, Scene} from '../types';
import {Aurora, BottomShade, FullFrame, Media} from './Backdrop';

// Area konten: di bawah progress bar (atas) dan di atas caption (y ≥ 1200).
const TOP = 230;
const BOTTOM = 1150;

type P = {scene: Scene; palette: Palette; brand: string};

// ------------------------------------------------------------------ elemen kecil
/** Label kecil berbentuk pil. */
const Chip: React.FC<{text: string; palette: Palette; delay?: number; style?: CSSProperties; size?: number}> = ({
	text,
	palette,
	delay = 0.1,
	style,
	size = 34,
}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const s = springAt(t, fps, delay, {damping: 13, stiffness: 170});
	if (!text) return null;
	return (
		<div
			style={{
				display: 'inline-block',
				background: palette.accent,
				color: ink(palette.accent),
				fontFamily: BODY,
				fontWeight: 800,
				fontSize: size,
				letterSpacing: 2,
				textTransform: 'uppercase',
				padding: `${size * 0.36}px ${size * 0.8}px`,
				borderRadius: 999,
				boxShadow: `0 14px 40px ${rgba(palette.accent, 0.4)}`,
				opacity: interpolate(s, [0, 0.4], [0, 1], clamp),
				transform: `translateY(${(1 - s) * 30}px) scale(${0.85 + 0.15 * s})`,
				...style,
			}}
		>
			{text}
		</div>
	);
};

/** Kata-kata besar yang muncul satu per satu dari balik "masker". */
const WordsReveal: React.FC<{
	text: string;
	size: number;
	palette: Palette;
	delay?: number;
	accentLast?: boolean;
	uppercase?: boolean;
}> = ({text, size, palette, delay = 0.05, accentLast = true, uppercase = true}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const words = text.split(/\s+/).filter(Boolean);
	return (
		<div style={{display: 'flex', flexWrap: 'wrap', justifyContent: 'center', columnGap: size * 0.24, rowGap: size * 0.02}}>
			{words.map((w, i) => {
				const s = springAt(t, fps, delay + i * 0.08, {damping: 16, stiffness: 140, mass: 0.8});
				const colored = accentLast && words.length > 1 && i === words.length - 1;
				return (
					<span key={i} style={{display: 'inline-block', overflow: 'hidden', paddingBottom: size * 0.08, marginBottom: -size * 0.08}}>
						<span
							style={{
								display: 'inline-block',
								fontFamily: DISPLAY,
								fontWeight: 800,
								fontSize: size,
								lineHeight: 1.02,
								letterSpacing: -size * 0.02,
								textTransform: uppercase ? 'uppercase' : 'none',
								color: colored ? palette.highlight : '#ffffff',
								textShadow: '0 10px 40px rgba(0,0,0,0.45)',
								transform: `translateY(${(1 - s) * 130}%) rotate(${(1 - s) * 6}deg)`,
							}}
						>
							{w}
						</span>
					</span>
				);
			})}
		</div>
	);
};

const autoSize = (text: string, base: number, maxWidth = 920): number => {
	const words = text.split(/\s+/).filter(Boolean);
	const longest = Math.max(1, ...words.map((w) => w.length));
	const byCount = words.length <= 2 ? base : words.length <= 4 ? base * 0.84 : base * 0.7;
	return Math.round(Math.min(byCount, maxWidth / (longest * 0.62)));
};

/** Kolom konten di tengah area aman. */
const Stack: React.FC<{children: React.ReactNode; gap?: number; top?: number; bottom?: number}> = ({
	children,
	gap = 40,
	top = TOP,
	bottom = BOTTOM,
}) => (
	<div
		style={{
			position: 'absolute',
			top,
			height: bottom - top,
			left: 80,
			right: 80,
			display: 'flex',
			flexDirection: 'column',
			alignItems: 'center',
			justifyContent: 'center',
			gap,
			textAlign: 'center',
		}}
	>
		{children}
	</div>
);

const Sub: React.FC<{text: string; delay: number; size?: number}> = ({text, delay, size = 42}) => {
	const t = useT();
	const o = ease(t, delay, delay + 0.4);
	if (!text) return null;
	return (
		<div
			style={{
				fontFamily: BODY,
				fontWeight: 600,
				fontSize: size,
				lineHeight: 1.3,
				color: 'rgba(255,255,255,0.88)',
				maxWidth: 860,
				opacity: o,
				transform: `translateY(${(1 - o) * 20}px)`,
				textShadow: '0 4px 20px rgba(0,0,0,0.5)',
			}}
		>
			{text}
		</div>
	);
};

// ------------------------------------------------------------------ layout: illustration
const Illustration: React.FC<P> = ({scene, palette}) => (
	<div style={{position: 'absolute', top: 200, left: 70}}>
		<Chip text={scene.text} palette={palette} />
	</div>
);

// ------------------------------------------------------------------ layout: asset
const Glow: React.FC<{x: number; y: number; size: number; color: string; strength: number}> = ({x, y, size, color, strength}) => (
	<div
		style={{
			position: 'absolute',
			left: x - size / 2,
			top: y - size / 2,
			width: size,
			height: size,
			borderRadius: '50%',
			background: `radial-gradient(circle, ${rgba(color, 0.55 * strength)} 0%, transparent 65%)`,
		}}
	/>
);

const Hero: React.FC<P & {asset: Asset}> = ({scene, palette, asset}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const s = springAt(t, fps, 0, {damping: 12, stiffness: 110, mass: 0.9});
	const box = fitBox(asset.w, asset.h, 760, 680);
	const cy = 590;
	const float = Math.sin(t * 1.7) * 14;
	return (
		<>
			<Glow x={540} y={cy} size={1000} color={palette.accent} strength={s} />
			{asset.alpha ? (
				<div
					style={{
						position: 'absolute',
						left: 540 - box.w * 0.36,
						top: cy + box.h / 2 + 10,
						width: box.w * 0.72,
						height: 60,
						borderRadius: '50%',
						background: 'radial-gradient(ellipse, rgba(0,0,0,0.45), transparent 70%)',
						opacity: s,
						transform: `scale(${1 - float / 120})`,
					}}
				/>
			) : null}
			<div
				style={{
					position: 'absolute',
					left: 540 - box.w / 2,
					top: cy - box.h / 2,
					width: box.w,
					height: box.h,
					opacity: interpolate(s, [0, 0.35], [0, 1], clamp),
					transform: `translateY(${float + (1 - s) * 180}px) scale(${0.72 + 0.28 * s}) rotate(${(1 - s) * -10}deg)`,
				}}
			>
				<Media
					asset={asset}
					style={
						asset.alpha
							? {filter: 'drop-shadow(0 34px 44px rgba(0,0,0,0.5))'}
							: {borderRadius: 36, boxShadow: '0 40px 90px rgba(0,0,0,0.55)', border: '3px solid rgba(255,255,255,0.18)'}
					}
				/>
			</div>
			<div style={{position: 'absolute', top: cy + 380, left: 0, right: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16}}>
				<Chip text={scene.text} palette={palette} delay={0.35} />
				<Sub text={scene.subtext} delay={0.55} size={38} />
			</div>
		</>
	);
};

const Phone: React.FC<P & {asset: Asset}> = ({scene, palette, asset}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const {duration} = useScene();
	const s = springAt(t, fps, 0, {damping: 15, stiffness: 100, mass: 0.9});
	const PW = 500;
	const PH = 980;
	const BEZEL = 16;
	const sw = PW - BEZEL * 2;
	const sh = PH - BEZEL * 2;
	const dispH = asset.kind === 'image' ? (sw * asset.h) / Math.max(asset.w, 1) : sh;
	const overflow = Math.max(0, dispH - sh);
	const scroll = overflow > 0 ? ease(t, 0.9, Math.max(1.5, duration - 0.4), (x) => x * x * (3 - 2 * x)) * overflow : 0;
	const float = Math.sin(t * 1.4) * 8;
	return (
		<>
			<Glow x={540} y={680} size={1100} color={palette.accent} strength={s * 0.8} />
			<div
				style={{
					position: 'absolute',
					left: 540 - PW / 2,
					top: 180,
					width: PW,
					height: PH,
					borderRadius: 72,
					background: '#0c0c11',
					padding: BEZEL,
					boxShadow: '0 50px 120px rgba(0,0,0,0.6), inset 0 0 0 2px rgba(255,255,255,0.14)',
					transform: `translateY(${(1 - s) * 1100 + float}px) rotate(${(1 - s) * 10 - 2}deg)`,
				}}
			>
				<div style={{width: sw, height: sh, borderRadius: 58, overflow: 'hidden', background: '#000', position: 'relative'}}>
					{overflow > 0 ? (
						<div style={{position: 'absolute', left: 0, top: -scroll, width: sw, height: dispH}}>
							<Media asset={asset} />
						</div>
					) : (
						<Media asset={asset} />
					)}
					<div style={{position: 'absolute', top: 16, left: sw / 2 - 66, width: 132, height: 34, borderRadius: 20, background: '#000'}} />
				</div>
			</div>
			<div style={{position: 'absolute', top: 1030, left: 70, transform: 'rotate(-4deg)', display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 12}}>
				<Chip text={scene.text} palette={palette} delay={0.45} />
			</div>
		</>
	);
};

const Card: React.FC<P & {asset: Asset}> = ({scene, palette, asset}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const {index} = useScene();
	const s = springAt(t, fps, 0, {damping: 11, stiffness: 90, mass: 0.9});
	const box = fitBox(asset.w, asset.h, 740, 700);
	const tilt = index % 2 ? 3.5 : -3.5;
	const cy = 600;
	return (
		<>
			<div
				style={{
					position: 'absolute',
					left: 540 - box.w / 2 - 18,
					top: cy - box.h / 2 - 18,
					padding: 18,
					background: '#ffffff',
					borderRadius: 26,
					boxShadow: '0 40px 100px rgba(0,0,0,0.55)',
					opacity: interpolate(s, [0, 0.3], [0, 1], clamp),
					transform: `translateY(${(1 - s) * -900}px) rotate(${tilt + (1 - s) * tilt * 4}deg)`,
				}}
			>
				<div style={{width: box.w, height: box.h, borderRadius: 12, overflow: 'hidden'}}>
					<Media asset={asset} />
				</div>
			</div>
			<div style={{position: 'absolute', top: cy + box.h / 2 + 50, left: 0, right: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 14}}>
				<Chip text={scene.text} palette={palette} delay={0.4} />
				<Sub text={scene.subtext} delay={0.6} size={38} />
			</div>
		</>
	);
};

const Logo: React.FC<P & {asset: Asset}> = ({scene, palette, asset}) => {
	const t = useT();
	const reveal = ease(t, 0.1, 0.8);
	const box = fitBox(asset.w, asset.h, 680, 400);
	return (
		<Stack gap={56}>
			<div style={{position: 'relative', width: box.w, height: box.h}}>
				<Glow x={box.w / 2} y={box.h / 2} size={Math.max(box.w, box.h) * 1.8} color={palette.accent} strength={reveal} />
				<div
					style={{
						position: 'absolute',
						inset: 0,
						clipPath: `inset(0 ${(1 - reveal) * 100}% 0 0)`,
						transform: `scale(${0.92 + 0.08 * reveal})`,
					}}
				>
					<Media
						asset={asset}
						fit="contain"
						style={asset.alpha ? {filter: 'drop-shadow(0 20px 40px rgba(0,0,0,0.4))'} : {borderRadius: 28, boxShadow: '0 30px 70px rgba(0,0,0,0.5)'}}
					/>
				</div>
			</div>
			{scene.text ? <WordsReveal text={scene.text} size={autoSize(scene.text, 88)} palette={palette} delay={0.6} uppercase={false} /> : null}
			<Sub text={scene.subtext} delay={0.9} />
		</Stack>
	);
};

// ------------------------------------------------------------------ layout: statement
const Statement: React.FC<P> = ({scene, palette}) => {
	const t = useT();
	const words = scene.text.split(/\s+/).filter(Boolean).length;
	return (
		<Stack gap={44}>
			<div style={{width: 150, height: 14, borderRadius: 7, background: palette.accent, transform: `scaleX(${ease(t, 0, 0.45)})`}} />
			<WordsReveal text={scene.text} size={autoSize(scene.text, 168)} palette={palette} />
			<Sub text={scene.subtext} delay={0.25 + words * 0.08} />
		</Stack>
	);
};

// ------------------------------------------------------------------ layout: list
const List: React.FC<P> = ({scene, palette}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const n = scene.items.length;
	const rowH = n > 4 ? 108 : 122;
	const font = n > 4 ? 50 : 56;
	let active = -1;
	scene.items.forEach((_, i) => {
		if (t >= (scene.times[i] ?? 0)) active = i;
	});
	const head = ease(t, 0, 0.4);
	return (
		<Stack gap={20}>
			{scene.text ? (
				<div style={{marginBottom: 26, opacity: head, transform: `translateY(${(1 - head) * 24}px)`}}>
					<div style={{fontFamily: DISPLAY, fontWeight: 800, fontSize: 70, color: '#fff', lineHeight: 1.05, textShadow: '0 8px 30px rgba(0,0,0,0.4)'}}>
						{scene.text}
					</div>
					<div style={{margin: '18px auto 0', width: 120, height: 10, borderRadius: 5, background: palette.accent}} />
				</div>
			) : null}
			{scene.items.map((it, i) => {
				const at = scene.times[i] ?? 0.4 + i * 0.5;
				const s = springAt(t, fps, at, {damping: 14, stiffness: 170, mass: 0.6});
				const on = i === active;
				return (
					<div
						key={i}
						style={{
							width: 900,
							height: rowH,
							display: 'flex',
							alignItems: 'center',
							gap: 28,
							padding: '0 30px',
							borderRadius: 32,
							background: on ? rgba(palette.accent, 0.2) : 'rgba(255,255,255,0.08)',
							border: `2px solid ${on ? palette.accent : 'rgba(255,255,255,0.12)'}`,
							opacity: interpolate(s, [0, 0.4], [0, 1], clamp) * (on || active < i ? 1 : 0.8),
							transform: `translateX(${(1 - s) * 160}px) scale(${on ? 1.02 : 1})`,
						}}
					>
						<div
							style={{
								width: rowH - 36,
								height: rowH - 36,
								borderRadius: '50%',
								flexShrink: 0,
								background: rgba(palette.accent, 0.25),
								border: `2px solid ${palette.accent}`,
								display: 'flex',
								alignItems: 'center',
								justifyContent: 'center',
								fontSize: font * 0.8,
							}}
						>
							{it.icon}
						</div>
						<div style={{flex: 1, textAlign: 'left', fontFamily: BODY, fontWeight: 800, fontSize: font, color: '#fff', lineHeight: 1.1}}>
							{it.label}
						</div>
						<div style={{fontFamily: DISPLAY, fontWeight: 800, fontSize: 40, color: 'rgba(255,255,255,0.32)'}}>
							{String(i + 1).padStart(2, '0')}
						</div>
					</div>
				);
			})}
		</Stack>
	);
};

// ------------------------------------------------------------------ layout: stat
const parseNumber = (text: string) => {
	const m = text.match(/^(\D*?)(\d[\d.,]*)(.*)$/);
	if (!m) return null;
	const [, pre, num, post] = m;
	let value: number;
	let decimals = 0;
	let group = '';
	let dec = ',';
	if (/^\d{1,3}([.,]\d{3})+$/.test(num)) {
		group = num.includes('.') ? '.' : ',';
		value = Number(num.split(group).join(''));
	} else if (/[.,]/.test(num)) {
		dec = num.includes(',') ? ',' : '.';
		const [a, b = ''] = num.split(dec);
		decimals = b.length;
		value = Number(`${a}.${b}`);
	} else {
		value = Number(num);
	}
	const format = (v: number) => {
		if (decimals) return v.toFixed(decimals).replace('.', dec);
		const s = String(Math.round(v));
		return group ? s.replace(/\B(?=(\d{3})+(?!\d))/g, group) : s;
	};
	return {pre, post, value, format};
};

const Stat: React.FC<P> = ({scene, palette}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const parsed = parseNumber(scene.text.trim());
	const p = ease(t, 0.1, 1.3);
	const pct = parsed && parsed.post.trim().startsWith('%') ? Math.min(parsed.value / 100, 1) : 1;
	const shown = parsed ? `${parsed.pre}${parsed.format(parsed.value * p)}${parsed.post}` : scene.text;
	const size = Math.min(220, Math.round(560 / (Math.max(scene.text.length, 2) * 0.6)));
	const R = 300;
	const C = 2 * Math.PI * R;
	const pop = springAt(t, fps, 0, {damping: 12, stiffness: 120});
	return (
		<Stack gap={50}>
			<div style={{position: 'relative', width: 680, height: 680, transform: `scale(${0.8 + 0.2 * pop})`, opacity: pop}}>
				<svg width={680} height={680} style={{position: 'absolute', inset: 0, transform: 'rotate(-90deg)'}}>
					<circle cx={340} cy={340} r={R} fill="none" stroke="rgba(255,255,255,0.12)" strokeWidth={26} />
					<circle
						cx={340}
						cy={340}
						r={R}
						fill="none"
						stroke={palette.accent}
						strokeWidth={26}
						strokeLinecap="round"
						strokeDasharray={C}
						strokeDashoffset={C * (1 - pct * p)}
					/>
				</svg>
				<div
					style={{
						position: 'absolute',
						inset: 0,
						display: 'flex',
						alignItems: 'center',
						justifyContent: 'center',
						fontFamily: DISPLAY,
						fontWeight: 800,
						fontSize: size,
						color: palette.highlight,
						letterSpacing: -size * 0.03,
						textShadow: '0 10px 40px rgba(0,0,0,0.45)',
					}}
				>
					{shown}
				</div>
			</div>
			<Sub text={scene.subtext} delay={0.5} size={50} />
		</Stack>
	);
};

// ------------------------------------------------------------------ layout: cta
const Cta: React.FC<P> = ({scene, palette, brand}) => {
	const t = useT();
	const {fps} = useVideoConfig();
	const asset = scene.asset;
	const pop = springAt(t, fps, 0, {damping: 12, stiffness: 110});
	const btn = springAt(t, fps, 0.6, {damping: 10, stiffness: 160});
	const pulse = t > 1.2 ? 1 + Math.sin((t - 1.2) * 5) * 0.035 : 1;
	const box = asset ? fitBox(asset.w, asset.h, 440, 380) : null;
	return (
		<Stack gap={46}>
			{asset && box ? (
				<div
					style={{
						width: box.w,
						height: box.h,
						opacity: pop,
						transform: `translateY(${Math.sin(t * 1.6) * 10 + (1 - pop) * 80}px) scale(${0.8 + 0.2 * pop})`,
					}}
				>
					<Media
						asset={asset}
						fit="contain"
						style={asset.alpha ? {filter: 'drop-shadow(0 26px 40px rgba(0,0,0,0.5))'} : {borderRadius: 28, boxShadow: '0 30px 80px rgba(0,0,0,0.5)'}}
					/>
				</div>
			) : null}
			<WordsReveal text={scene.text || 'Follow'} size={autoSize(scene.text || 'Follow', 120)} palette={palette} delay={0.15} />
			{scene.subtext ? (
				<div
					style={{
						background: palette.accent,
						color: ink(palette.accent),
						fontFamily: BODY,
						fontWeight: 800,
						fontSize: 46,
						padding: '26px 60px',
						borderRadius: 999,
						boxShadow: `0 24px 60px ${rgba(palette.accent, 0.45)}`,
						opacity: interpolate(btn, [0, 0.4], [0, 1], clamp),
						transform: `scale(${(0.7 + 0.3 * btn) * pulse})`,
					}}
				>
					{scene.subtext}
				</div>
			) : null}
			{brand ? (
				<div style={{fontFamily: BODY, fontWeight: 700, fontSize: 38, color: 'rgba(255,255,255,0.8)', opacity: ease(t, 0.9, 1.3)}}>{brand}</div>
			) : null}
		</Stack>
	);
};

// ------------------------------------------------------------------ penyusun
/** Latar scene: ilustrasi AI / aset penuh / gradasi, diredupkan sesuai layout. */
export const SceneBackdrop: React.FC<{scene: Scene; palette: Palette}> = ({scene, palette}) => {
	const {layout, asset, assetStyle, image, motion} = scene;
	if (layout === 'animation' && scene.video) {
		// Animasi 2D sudah dirender FFmpeg (latar + karakter bergerak), tinggal diputar.
		return (
			<AbsoluteFill style={{background: palette.bg}}>
				<OffthreadVideo src={staticFile(scene.video)} muted style={{width: '100%', height: '100%', objectFit: 'cover'}} />
			</AbsoluteFill>
		);
	}
	if (layout === 'asset' && asset && assetStyle === 'full') {
		return <FullFrame asset={asset} motion={motion} palette={palette} />;
	}
	if (!image) return <Aurora palette={palette} />;
	const dim = layout === 'illustration' ? 0 : layout === 'asset' ? 0.45 : 0.58;
	return <FullFrame src={image} motion={motion} dim={dim} palette={palette} />;
};

export const SceneContent: React.FC<P> = (p) => {
	const {scene} = p;
	switch (scene.layout) {
		case 'illustration':
		case 'animation':
			return <Illustration {...p} />;
		case 'asset': {
			const asset = scene.asset;
			if (!asset) return <Statement {...p} />;
			if (scene.assetStyle === 'full') return <Illustration {...p} />;
			if (scene.assetStyle === 'phone') return <Phone {...p} asset={asset} />;
			if (scene.assetStyle === 'card') return <Card {...p} asset={asset} />;
			if (scene.assetStyle === 'logo') return <Logo {...p} asset={asset} />;
			return <Hero {...p} asset={asset} />;
		}
		case 'list':
			return <List {...p} />;
		case 'stat':
			return <Stat {...p} />;
		case 'cta':
			return <Cta {...p} />;
		default:
			return <Statement {...p} />;
	}
};

export const SceneShade: React.FC<{scene: Scene; palette: Palette}> = ({scene, palette}) => (
	<BottomShade palette={palette} strong={scene.layout === 'illustration' || scene.layout === 'animation' || scene.assetStyle === 'full'} />
);
