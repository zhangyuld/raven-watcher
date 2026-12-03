/** Derive Windows icon resolutions from the approved generated raster artwork. */
const { app, nativeImage } = require('electron')
const fs = require('node:fs')
const path = require('node:path')
app.whenReady().then(() => {
  const directory = path.join(__dirname, '../desktop/assets')
  const source = nativeImage.createFromPath(path.join(directory, 'raven-source.png'))
  const sizes = [16, 24, 32, 48, 64, 128, 256]
  const images = sizes.map(size => source.resize({ width: size, height: size, quality: 'best' }).toPNG())
  const header = Buffer.alloc(6 + 16 * sizes.length)
  header.writeUInt16LE(1, 2); header.writeUInt16LE(sizes.length, 4)
  let offset = header.length
  sizes.forEach((size, index) => {
    const entry = 6 + index * 16
    header[entry] = header[entry + 1] = size === 256 ? 0 : size
    header.writeUInt16LE(1, entry + 4); header.writeUInt16LE(32, entry + 6)
    header.writeUInt32LE(images[index].length, entry + 8); header.writeUInt32LE(offset, entry + 12)
    offset += images[index].length
  })
  fs.writeFileSync(path.join(directory, 'raven.ico'), Buffer.concat([header, ...images]))
  const logo = source.resize({ width: 256, height: 256, quality: 'best' }).toPNG()
  fs.writeFileSync(path.join(directory, 'raven.png'), logo)
  fs.writeFileSync(path.join(__dirname, '../frontend/src/assets/branding/raven.png'), logo)
  app.quit()
}).catch(error => { console.error(error); app.exit(1) })
