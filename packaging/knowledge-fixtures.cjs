/** Tiny self-contained documents let frozen-backend tests run without a system Python. */
const docx = Buffer.from('UEsDBBQAAAAIANaAXF10JJxTuwAAAD4BAAATAAAAW0NvbnRlbnRfVHlwZXNdLnhtbJWQuQ7CMAyGX6XKiqgRAwNquwArMPACVuq2EbkUuxxvT8o1sDHa//FZrk73SFzcnPVcq0EkrgFYD+SQyxDJZ6ULyaHkMfUQUZ+xJ1guFivQwQt5mcvUoZpqSx2OVordLa/ZBF+rRJZVsXkZJ1atMEZrNErW4eLbH8r8TShz8unhwUSeZYOCpjpcKCXTUnHEJHt0uQ6uIbXQBj26jCgn41+80HVG0zc/tcUUNDEb3ztbfhWHxn/ugOfbmgdQSwMEFAAAAAgA1oBcXWF7L0OJAAAA8gAAAAsAAABfcmVscy8ucmVsc43POw4CIRAG4KsQDrCzWlgYoLLZ1ngBAsMjLo8MGPX2UlisxsJy5p98f0accdU9ltxCrI090pqb5KH3egRoJmDSbSoV80hcoaT7GMlD1eaqPcJ+ng9AW4MrsTXZYiWnxe44uzwr/mMX56LBUzG3hLn/qPi6GLImj13yeyEL9r2eBstBCfh4Ub0AUEsDBBQAAAAIANaAXF3xvaNwhgAAAKsAAAARAAAAd29yZC9kb2N1bWVudC54bWxFzkEOwiAQBdCrkB7AaTRxQZCN7k1cGLcII20sMwSo6O0tdeHm/Ux+8jOqSsd2DkhFvMNEWdZDN5QSJUC2AwaTNxyRlu7BKZiynMlD5eRiYos5j+TDBNu+30MwI3VaVXln92kZG6lR9MW8kMR1xp04nY838SSuEzqPClrdTKtx9TcB//f0F1BLAQIUABQAAAAIANaAXF10JJxTuwAAAD4BAAATAAAAAAAAAAAAAACAAQAAAABbQ29udGVudF9UeXBlc10ueG1sUEsBAhQAFAAAAAgA1oBcXWF7L0OJAAAA8gAAAAsAAAAAAAAAAAAAAIAB7AAAAF9yZWxzLy5yZWxzUEsBAhQAFAAAAAgA1oBcXfG9o3CGAAAAqwAAABEAAAAAAAAAAAAAAIABngEAAHdvcmQvZG9jdW1lbnQueG1sUEsFBgAAAAADAAMAuQAAAFMCAAAAAA==', 'base64')
/** Generate a standards-shaped text PDF with explicit object offsets. */
function textPdf() {
  const stream = 'BT /F1 12 Tf 30 200 Td (Raven Vue3 PDF knowledge) Tj ET'
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>', '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`]
  let output = '%PDF-1.4\n', offsets = [0]
  for (let index = 0; index < objects.length; index++) { offsets.push(Buffer.byteLength(output)); output += `${index + 1} 0 obj\n${objects[index]}\nendobj\n` }
  const start = Buffer.byteLength(output)
  output += `xref\n0 6\n0000000000 65535 f \n${offsets.slice(1).map(offset => `${String(offset).padStart(10, '0')} 00000 n \n`).join('')}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`
  return Buffer.from(output)
}
module.exports = [{ name: 'fixture.md', data: Buffer.from('# 渡鸦\n\n渡鸦使用 Vue3。') }, { name: 'fixture.txt', data: Buffer.from('渡鸦 TXT 资料与 LangGraph。') }, { name: 'fixture.docx', data: docx }, { name: 'fixture.pdf', data: textPdf() }]
