import React from 'react';
import {Composition} from 'remotion';
import {VideoBanHang, totalFrames, FPS} from './VideoBanHang';
import type {VideoProps} from './types';
import demo from '../props/hp108w.json';

export const RemotionRoot: React.FC = () => (
  <Composition
    id="VideoBanHang"
    component={VideoBanHang as unknown as React.FC<Record<string, unknown>>}
    width={1080}
    height={1920}
    fps={FPS}
    durationInFrames={totalFrames(demo as VideoProps)}
    defaultProps={demo as unknown as Record<string, unknown>}
    calculateMetadata={({props}) => ({durationInFrames: totalFrames(props as unknown as VideoProps)})}
  />
);
