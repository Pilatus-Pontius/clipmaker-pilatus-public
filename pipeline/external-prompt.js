'use strict';
const L = require('./lib');
const F = require('./frames');
const cfg=L.readJson(process.argv[2]);
const sc=cfg.scenes.find(s=>s.id===process.argv[3] && s.enabled!==false);
if (!sc) throw new Error('Unknown scene');
process.stdout.write(JSON.stringify({frame:F.buildPrompt(cfg,sc),motion:L.motionPrompt(cfg,sc)}));
