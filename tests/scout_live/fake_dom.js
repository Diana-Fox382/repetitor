// Подделка документов Illustrator и Photoshop: скрипт разведчика приходит на вход, ответ уходит на выход.
const role = process.argv[2], v = JSON.parse(process.argv[3]);
const code = require('fs').readFileSync(0, 'utf8').trim().replace(/;$/, '');
const run = (app, more) => new Function('app', ...Object.keys(more), 'return ' + code)(app, ...Object.values(more));
if (role === 'illustrator') {
  const doc = {saved: true, rulerUnits: 'RulerUnits.Pixels', rulerOrigin: [0, 0], layers: [1, 2], pageItems: {length: 5}, activeLayer: {locked: false},
    artboards: {length: 1, 0: {artboardRect: [0, 400, 600, 0]}, getActiveArtboardIndex: () => 0}, views: [1], selection: [], defaultStrokeWidth: 1,
    activeView: {bounds: v, centerPoint: [(v[0] + v[2]) / 2, (v[1] + v[3]) / 2], zoom: 0.9, rotateAngle: 0, screenMode: 'ScreenMode.DESKTOP'}};
  console.log(run({version: '30.1', locale: 'ru_RU', documents: {length: 1}, activeDocument: doc, getSelectedToolName: () => 'Adobe Pen Tool'}, {}));
} else {
  const T = {BOOLEANTYPE: 'b', INTEGERTYPE: 'i', DOUBLETYPE: 'd', UNITDOUBLE: 'u', STRINGTYPE: 's', ENUMERATEDTYPE: 'e', OBJECTTYPE: 'o', LISTTYPE: 'l'};
  const desc = (rows) => { const at = (k) => (rows.find((r) => r[0] === k) || rows[k])[2]; return {count: rows.length, getKey: (i) => rows[i][0],
    getType: (k) => (rows.find((r) => r[0] === k) || rows[k])[1], getBoolean: at, getInteger: at, getDouble: at, getUnitDoubleValue: at, getString: at,
    getEnumerationValue: at, getObjectValue: at, getList: at}; };
  const active = desc([['globalBounds', 'o', desc([['top', 'd', v[1]], ['left', 'd', v[0]], ['bottom', 'd', v[1] + 560], ['right', 'd', v[0] + 660]])],
    ['viewTransform', 'l', desc([0.5, 0, 0, 0.5, v[2], v[3]].map((x, i) => [i, 'd', x]))]]);
  const props = {hasUserMask: desc([['hasUserMask', 'b', false]]), zoom: desc([['zoom', 'u', 0.5]]), viewInfo: desc([['viewInfo', 'o', desc([['activeView', 'o', active]])]])};
  class ActionReference { putProperty(a, b) { this.prop = b; } putEnumerated() {} }
  const px = (n) => ({as: () => n});
  const doc = {saved: true, historyStates: {length: 1}, width: px(1080), height: px(720), resolution: 72, mode: 'DocumentMode.RGB', layers: [1],
    activeLayer: {typename: 'ArtLayer', kind: 'LayerKind.NORMAL', isBackgroundLayer: true}, quickMaskMode: false, selection: {get bounds() { throw new Error('none'); }}};
  console.log(run({version: '26.1', locale: 'ru_RU', documents: {length: 1}, currentTool: 'moveTool', activeDocument: doc},
    {ActionReference, DescValueType: T, stringIDToTypeID: (s) => s, typeIDToStringID: (s) => s, executeActionGet: (r) => props[r.prop] || (() => { throw new Error('none'); })()}));
}
