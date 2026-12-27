import {initCollection} from "./collection.js";

const section = document.getElementById("collection");
section.inert = true;
initCollection(() => {}).finally(() => { section.inert = false; });
