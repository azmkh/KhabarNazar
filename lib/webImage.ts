import type { ImagePickerAsset } from 'expo-image-picker';

/** Types the backend accepts (ALLOWED_IMAGE_TYPES) and its upload limit (MAX_UPLOAD_SIZE_MB). */
export const UPLOAD_TYPES = ['image/jpeg', 'image/png', 'image/webp'];
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
/** Same as the backend's MAX_IMAGE_PIXELS (decompression-bomb guard). */
const MAX_PIXELS = 40_000_000;

/**
 * Web only: make a picked photo uploadable without changing photos that already are.
 *
 * iPhone photos are often HEIC. Safari usually hands the page a JPEG copy, but not always (for
 * example a .heic file chosen from Files). A photo whose type the backend refuses, or that is over
 * 10 MB, is redrawn here and saved as JPEG (Safari can decode HEIC), at full size when that fits
 * and smaller only when it must. A JPEG, PNG or WebP under the limit is returned untouched, so
 * results for ordinary uploads stay exactly as they are.
 */
export async function prepareWebImage(asset: ImagePickerAsset): Promise<ImagePickerAsset> {
  const type = (asset.mimeType || '').toLowerCase();
  const size = asset.fileSize ?? 0;
  if (UPLOAD_TYPES.includes(type) && size <= MAX_UPLOAD_BYTES) return asset;

  const source = await loadImage(asset.uri);
  let scale = Math.min(1, Math.sqrt(MAX_PIXELS / (source.width * source.height)));
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const blob = await drawJpeg(source, scale);
    if (blob.size <= MAX_UPLOAD_BYTES) {
      const width = Math.round(source.width * scale);
      const height = Math.round(source.height * scale);
      const name = (asset.fileName || 'photo').replace(/\.[^.]+$/, '') + '.jpg';
      return {
        ...asset,
        uri: URL.createObjectURL(blob),
        mimeType: 'image/jpeg',
        fileName: name,
        fileSize: blob.size,
        width,
        height,
        file: new File([blob], name, { type: 'image/jpeg' }),
      };
    }
    scale *= 0.75;
  }
  throw new Error('This image is too large to upload. Choose a smaller one or a screenshot.');
}

function loadImage(uri: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error(
      'This photo format cannot be opened here. In Photos, share it as a JPEG or take a screenshot of it.',
    ));
    image.src = uri;
  });
}

function drawJpeg(image: HTMLImageElement, scale: number): Promise<Blob> {
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext('2d');
  if (!context) return Promise.reject(new Error('Could not prepare the image.'));
  // White behind transparent pixels (a PNG over the limit), since JPEG has no transparency.
  context.fillStyle = '#FFFFFF';
  context.fillRect(0, 0, canvas.width, canvas.height);
  // Browsers apply the photo's EXIF rotation when drawing, so the JPEG comes out upright.
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('Could not prepare the image.'))), 'image/jpeg', 0.92);
  });
}
