import type { CSSProperties } from 'react';
import { createImage } from '../../core/factories';
import type { ImageElement } from '../../core/types';
import { boxStyle, filtersCss, strokeCss } from '../shared/style';
import type { ElementDefinition, ElementViewProps } from '../types';
import { ImageInspector } from './Inspector';

function ImageElementView({ el, theme, interactive, resolveAsset }: ElementViewProps<ImageElement>) {
  const url = resolveAsset(el.assetId);
  const crop = el.crop;
  const img: CSSProperties = crop
    ? {
        position: 'absolute',
        width: `${100 / crop.w}%`,
        height: `${100 / crop.h}%`,
        left: `${(-crop.x * 100) / crop.w}%`,
        top: `${(-crop.y * 100) / crop.h}%`,
        objectFit: 'fill',
        maxWidth: 'none',
      }
    : {
        position: 'absolute',
        inset: 0,
        width: '100%',
        height: '100%',
        objectFit: el.fit === 'stretch' ? 'fill' : el.fit,
      };

  return (
    <div
      data-el-id={el.id}
      style={{
        ...boxStyle(el, theme, interactive),
        overflow: 'hidden',
        borderRadius: el.cornerRadius,
        border: el.stroke ? strokeCss(el.stroke, theme) : undefined,
        background: 'var(--sl-placeholder, #e2e8f0)',
      }}
    >
      {url && (
        <img
          src={url}
          alt={el.altText ?? ''}
          draggable={false}
          style={{ ...img, pointerEvents: 'none', filter: filtersCss(el.filters) }}
        />
      )}
    </div>
  );
}

export const imageElement: ElementDefinition<ImageElement> = {
  type: 'image',
  label: 'Image',
  icon: '🖼',
  View: ImageElementView,
  Inspector: ImageInspector,
  keepAspect: true,
  create: (overrides) => {
    if (!overrides?.assetId) throw new Error('An image element needs an assetId.');
    return createImage({ ...overrides, assetId: overrides.assetId });
  },
  defaultSize: (slide) => ({ w: Math.round(slide.w * 0.4), h: Math.round(slide.h * 0.4) }),
  getAssetIds: (el) => [el.assetId],
};
