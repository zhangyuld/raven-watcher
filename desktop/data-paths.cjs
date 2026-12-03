const path = require('node:path')

/** Resolve the Electron host's profile beneath the application data directory. @param {string} appData @returns {string} */
function mainDataDirectory(appData) {
  return path.join(appData, 'Raven-Watcher', 'Raven-Watcher-electron')
}

module.exports = { mainDataDirectory }
