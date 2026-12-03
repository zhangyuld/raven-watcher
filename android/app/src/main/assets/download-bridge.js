/** Send one explicitly requested Blob over the private native port; no global bridge is exposed. */
(function installRavenDownload(token, url, limit) {
  const receive = event => {
    if (event.data !== token || !event.ports[0]) return
    window.removeEventListener('message', receive)
    const port = event.ports[0]
    const fail = () => { port.postMessage(JSON.stringify({ error: true })); port.close() }
    fetch(url).then(response => {
      if (!response.ok) throw new Error('Attachment unavailable')
      return response.blob()
    }).then(blob => {
      if (blob.size > limit) throw new Error('Attachment too large')
      const reader = new FileReader()
      reader.onload = () => { port.postMessage(JSON.stringify({ data: reader.result })); port.close() }
      reader.onerror = fail
      reader.readAsDataURL(blob)
    }).catch(fail)
  }
  window.addEventListener('message', receive)
  setTimeout(() => window.removeEventListener('message', receive), 45000)
})
