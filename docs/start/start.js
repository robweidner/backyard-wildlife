"use strict";

const template = document.querySelector("#part");
const kit = document.querySelector("#kit");
for (const part of parts) {
  const row = template.content.cloneNode(true);
  row.querySelector("h3").textContent = part.name;
  row.querySelector(".purpose").textContent = part.purpose;
  row.querySelector(".alternative").textContent = part.alternative;
  row.querySelector(".status").textContent = part.status;
  const date = row.querySelector("time");
  date.dateTime = date.textContent = part.checked;
  kit.append(row);
}
