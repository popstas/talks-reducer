---
kind: fact
tags: []
by: c9019a3c-87e8-4b9f-8bee-d29daa5baa44
date: 2026-12-27
source: https://github.com/popstas/talks-reducer/pull/175
---
Tk/Tcl 8.6 (сборка talks-reducer на macOS, Tk 8.6.13): любой Python-поток, который зовёт Tk (включая root.after), получает свой кеш аллокатора Tcl (16 КБ + 704 байта), и он не освобождается. Новый поток каждые 5 с давал сотни МБ в сутки. Из периодических потоков Tk не трогать: результат забирает UI-поток своим таймером. Отдельно и намного меньше: каждая перерисовка оставляет 4 CGRegion и 4 HIShape, поэтому по таймеру виджеты без изменения данных не перерисовывать. Замер: leaks --outputGraph два раза и heap -diffFrom (с MallocStackLogging=1 видны TclpAlloc и GetCache); по одному счётчику CGRegion вывод не делать, смотреть footprint не меньше 20 минут.
