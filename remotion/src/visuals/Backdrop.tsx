import React from 'react';
import type {CSSProperties} from 'react';
import {AbsoluteFill, Img, Loop, OffthreadVideo, interpolate, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {clamp, rgba, useScene} from '../anim';
import type {Asset, Motion, Palette} from '../types';

/** Gerak kamera pelan (Ken Burns) selama scene. */
export const useCamera = (motion: Motion): string => {
	const frame = useCurrentFrame();
	const {frames} = useScene();
	const p = interpolate(frame, [0, Math.max(frames, 2)], [0, 1], clamp);
	switch (motion) {
		case 'zoom_out':
			return `scale(${interpolate(p, [0, 1], [1.2, 1.04])})`;
		case 'pan_left':
			return `scale(1.16) translateX(${interpolate(p, [0, 1], [4, -4])}%)`;
		case 'pan_right':
			return `scale(1.16) translateX(${interpolate(p, [0, 1], [-4, 4])}%)`;
		case 'pan_up':
			return `scale(1.16) translateY(${interpolate(p, [0, 1], [4, -4])}%)`;
		case 'pan_down':
			return `scale(1.16) translateY(${interpolate(p, [0, 1], [-4, 4])}%)`;
		default:
			return `scale(${interpolate(p, [0, 1], [1.04, 1.2])})`;
	}
};

/** Gambar atau video aset; video diputar berulang tanpa suara. */
export const Media: React.FC<{asset: Asset; style?: CSSProperties; fit?: 'cover' | 'contain'}> = ({asset, style, fit = 'cover'}) => {
	const {fps} = useVideoConfig();
	const css: CSSProperties = {width: '100%', height: '100%', objectFit: fit, display: 'block', ...style};
	if (asset.kind === 'video') {
		const clip = Math.max(1, Math.floor((asset.duration || 1) * fps));
		return (
			<Loop durationInFrames={clip} layout="none">
				<OffthreadVideo src={staticFile(asset.src)} muted style={css} />
			</Loop>
		);
	}
	return <Img src={staticFile(asset.src)} style={css} />;
};

/** Latar penuh dari ilustrasi AI atau aset, dengan gerak kamera. */
export const FullFrame: React.FC<{src?: string | null; asset?: Asset | null; motion: Motion; dim?: number; palette: Palette}> = ({
	src,
	asset,
	motion,
	dim = 0,
	palette,
}) => {
	const transform = useCamera(motion);
	return (
		<AbsoluteFill style={{overflow: 'hidden', background: palette.bg}}>
			<AbsoluteFill style={{transform}}>
				{asset ? (
					<Media asset={asset} />
				) : src ? (
					<Img src={staticFile(src)} style={{width: '100%', height: '100%', objectFit: 'cover'}} />
				) : null}
			</AbsoluteFill>
			{dim > 0 ? <AbsoluteFill style={{background: rgba(palette.bg, dim)}} /> : null}
		</AbsoluteFill>
	);
};

/** Latar gradasi bergerak (dipakai kalau scene tidak punya ilustrasi). */
export const Aurora: React.FC<{palette: Palette}> = ({palette}) => {
	const frame = useCurrentFrame();
	const {index} = useScene();
	const f = frame + index * 47;
	const x1 = 300 + Math.sin(f / 70) * 220;
	const y1 = 520 + Math.cos(f / 90) * 260;
	const x2 = 800 + Math.cos(f / 80) * 200;
	const y2 = 1300 + Math.sin(f / 100) * 260;
	return (
		<AbsoluteFill style={{background: palette.bg}}>
			<AbsoluteFill
				style={{
					background: [
						`radial-gradient(820px 820px at ${x1}px ${y1}px, ${rgba(palette.accent, 0.5)}, transparent 70%)`,
						`radial-gradient(760px 760px at ${x2}px ${y2}px, ${rgba(palette.highlight, 0.28)}, transparent 70%)`,
						`linear-gradient(165deg, ${rgba('#ffffff', 0.06)} 0%, transparent 45%)`,
					].join(', '),
				}}
			/>
			{/* cincin tipis dekoratif */}
			<div
				style={{
					position: 'absolute',
					left: 540 - 620 + Math.sin(f / 120) * 40,
					top: 860 - 620,
					width: 1240,
					height: 1240,
					borderRadius: '50%',
					border: `2px solid ${rgba('#ffffff', 0.07)}`,
				}}
			/>
		</AbsoluteFill>
	);
};

/** Bayangan bawah supaya caption selalu terbaca. */
export const BottomShade: React.FC<{palette: Palette; strong?: boolean}> = ({palette, strong}) => (
	<AbsoluteFill
		style={{
			background: `linear-gradient(180deg, transparent 0%, transparent ${strong ? 40 : 50}%, ${rgba(palette.bg, 0.6)} 66%, ${rgba(
				palette.bg,
				0.94,
			)} 100%)`,
		}}
	/>
);

const NOISE_SVG =
	"<svg xmlns='http://www.w3.org/2000/svg' width='256' height='256'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/><feColorMatrix values='0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 0.6 0'/></filter><rect width='100%' height='100%' filter='url(#n)'/></svg>";
const NOISE_URL = `url("data:image/svg+xml;charset=utf-8,${encodeURIComponent(NOISE_SVG)}")`;

/** Grain halus ala film di atas semua layer. */
export const Grain: React.FC = () => {
	const frame = useCurrentFrame();
	return (
		<AbsoluteFill
			style={{
				backgroundImage: NOISE_URL,
				backgroundPosition: `${(frame * 37) % 256}px ${(frame * 61) % 256}px`,
				opacity: 0.07,
				pointerEvents: 'none',
			}}
		/>
	);
};
