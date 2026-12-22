// Version allégée de hls.js : mêmes types que la version complète, qui ne les déclare pas
// pour l'export « hls.js/light ».
declare module 'hls.js/light' {
  export * from 'hls.js'
  export { default } from 'hls.js'
}
