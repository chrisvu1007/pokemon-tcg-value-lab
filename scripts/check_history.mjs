import assert from "node:assert/strict";
import {history} from "../app/static/history.js";
const end = Date.parse("2026-12-27");
const item = (days,amount,variant="normal",hour=0) => ({
  observed_at:new Date(end-days*86400000+hour*3600000).toISOString(),amount,variant
});
const records = [item(7,2),item(30,4),item(60,5),item(0,10),item(0,3,"holo",5),
  item(1,8),item(0,6,"normal",2),item(61,1)];
const result = history(records,records[0],end);
assert.equal(result.points.length,5);
assert.deepEqual(result.changes,[{days:7,percent:200},{days:30,percent:50},{days:60,percent:20}]);
assert.deepEqual(history(records.reverse(),records.at(-1),end),result);
assert.deepEqual(history([item(1,2),item(7,3),item(8,0)],null,end).changes,[]);
assert.deepEqual(history([item(1,2),item(8,4)],null,end).changes,[{days:7,percent:-50}]);
assert.deepEqual(history([],null,end).points,[]);
console.log("Price changes, missing dates, series isolation and daily selection passed.");
