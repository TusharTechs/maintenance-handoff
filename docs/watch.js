"use strict";

const film = document.getElementById("final-video");
const chapters = document.getElementById("film-chapters");
chapters.hidden = false;
chapters.addEventListener("click", (event) => {
  const chapter = event.target.closest("button[data-start]");
  if (!chapter) return;
  film.currentTime = Number(chapter.dataset.start);
  film.play().catch(() => {});
});
