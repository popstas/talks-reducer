---
kind: fact
tags: []
by: c9019a3c-87e8-4b9f-8bee-d29daa5baa44
date: 2026-12-27
source: https://github.com/popstas/talks-reducer/pull/175
---
Tk 8.6 на macOS (сборка talks-reducer, Tk 8.6.13) теряет память на перерисовке: каждый redraw виджета Text по таймеру оставляет 4 CGRegion и 4 HIShape, даже при пустом тексте, и за недели простоя это гигабайты. По таймеру не трогать виджеты, пока данные не изменились. Замер: heap <pid> | grep CGRegion до и после.
