// Crop and scale a PNG with CoreGraphics. argv: path x y w h maxSize (pixels; x,y from the top-left).
ObjC.import("AppKit");
ObjC.import("CoreGraphics");
function run(argv) {
  const [path, x, y, w, h, max] = [argv[0], ...argv.slice(1).map(Number)];
  const rep = $.NSBitmapImageRep.imageRepWithData($.NSData.dataWithContentsOfFile(path));
  let img = rep.CGImage;
  if (w > 0 && h > 0) img = $.CGImageCreateWithImageInRect(img, $.CGRectMake(x, y, w, h));
  const iw = $.CGImageGetWidth(img), ih = $.CGImageGetHeight(img);
  const s = Math.min(1, max / Math.max(iw, ih));
  const ow = Math.max(1, Math.round(iw * s)), oh = Math.max(1, Math.round(ih * s));
  const ctx = $.CGBitmapContextCreate(null, ow, oh, 8, 0, $.CGColorSpaceCreateDeviceRGB(), 1);
  $.CGContextSetInterpolationQuality(ctx, 3);
  $.CGContextDrawImage(ctx, $.CGRectMake(0, 0, ow, oh), img);
  const out = $.NSBitmapImageRep.alloc.initWithCGImage($.CGBitmapContextCreateImage(ctx));
  out.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $()).writeToFileAtomically(path, true);
  return ow + "x" + oh;
}
