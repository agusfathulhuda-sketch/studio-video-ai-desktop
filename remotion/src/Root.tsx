import React from 'react';
import {Composition} from 'remotion';
import {Main} from './Main';
import {sampleProps} from './sample';
import type {VideoProps} from './types';

export const RemotionRoot: React.FC = () => (
	<Composition
		id="Main"
		component={Main as unknown as React.FC<Record<string, unknown>>}
		width={1080}
		height={1920}
		fps={30}
		durationInFrames={300}
		defaultProps={sampleProps as unknown as Record<string, unknown>}
		calculateMetadata={({props}) => {
			const p = props as unknown as VideoProps;
			return {fps: p.fps || 30, durationInFrames: Math.max(30, Math.ceil(p.duration * (p.fps || 30)))};
		}}
	/>
);
