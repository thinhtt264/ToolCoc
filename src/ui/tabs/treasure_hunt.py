from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
from tkinter import ttk

from gametool.desktop.session import LdWindow, data_root, pin_ldplayer
from gametool.desktop.ticket import SessionReport
from gametool.features.treasure_hunt.assistant import Assistant
from gametool.features.treasure_hunt.session import open_source, track
from gametool.features.treasure_hunt.solver import Result, solve
from gametool.features.treasure_hunt.stages import STAGES
from gametool.features.treasure_hunt.trace import Calculation, Trace
from gametool.features.treasure_hunt.vision import BoardObservation


def build(
    tab: ttk.Frame,
    get_target: Callable[[], LdWindow | None] = lambda: None,
    on_tracking_changed: Callable[[], None] = lambda: None,
    can_start: Callable[[], bool] = lambda: True,
    on_report: Callable[[SessionReport], None] | None = None,
) -> tuple[Callable[[], bool], ttk.Button, Callable[[], None], Callable[[], bool]]:
    controls = ttk.Frame(tab)
    controls.pack(fill="x")
    ttk.Label(controls, text="Màn").pack(side="left")
    stage_picker = ttk.Combobox(
        controls,
        values=[*[str(i) for i in range(1, len(STAGES) + 1)], "Tự động"],
        state="readonly",
        width=8,
    )
    stage_picker.pack(side="left", padx=(4, 12))
    stage_picker.set("Tự động")
    ttk.Label(controls, text="Bộ vật phẩm").pack(side="left")
    set_picker = ttk.Combobox(controls, state="readonly", width=4)
    set_picker.pack(side="left", padx=4)
    summary = ttk.Label(tab)
    summary.pack(anchor="w", pady=(8, 4))
    items = ttk.Frame(tab)
    items.pack(anchor="w")
    board = tk.Canvas(tab, background="#e9d8c0", highlightthickness=0)
    board.pack(anchor="w", pady=8)
    status = ttk.Label(tab, text="Mở bảng đào trên LDPlayer rồi bấm Bắt đầu.")
    status.pack(anchor="w")
    legend = ttk.Frame(tab)
    legend.pack(anchor="w", pady=4)
    ttk.Label(legend, text="Tỷ lệ thấp").pack(side="left")
    scale = tk.Canvas(legend, width=92, height=10, highlightthickness=0)
    for index, color in enumerate(("#f5ede0", "#d4efd4", "#a4d5aa", "#5eac81", "#28664f")):
        scale.create_rectangle(index * 18, 0, (index + 1) * 18, 10, fill=color, outline="")
    scale.pack(side="left", padx=6)
    ttk.Label(
        legend, text="Cao    ·    ⛏ Nên đào    ·    ◆ Đã thấy vật phẩm    ·    × Ô trống"
    ).pack(
        side="left",
    )

    events: SimpleQueue[BoardObservation | str | None] = SimpleQueue()
    stop = Event()
    cancel = Event()
    capture: Thread | None = None
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="treasure-solver")
    job: Future[Result] | None = None
    drained: Future[None] | None = None
    observation: BoardObservation | None = None
    cells: tuple[str, ...] | None = None
    displayed: Result | None = None
    rendered_size = 0
    rendered_cells: dict[int, tuple[str, float | None, bool, bool, int, bytes | None]] = {}
    tile_images: dict[int, tk.PhotoImage] = {}
    inventory_images: list[tk.PhotoImage] = []
    poll_id: str | None = None
    assistant = Assistant(data_root())
    if assistant.exchange:
        ttk.Label(
            tab, text="Bàn vàng tự chia sẻ mẫu ảnh vật phẩm khi kết thúc màn."
        ).pack(anchor="w")
    calculation = Calculation(assistant.trace, 0, None, 0.0, False)
    active = False
    revision = ""
    manual = False
    recovering = False

    def stage_index() -> int:
        value = stage_picker.get()
        return int(value) - 1 if value.isdigit() else 0

    def draw(result: Result | None = None, *, pending: bool = False) -> tuple[int, ...]:
        recommendations = []
        nonlocal rendered_size
        dynamic = observation is not None and observation.yellow
        aims = observation.aims if observation is not None else ()
        size = 7 if dynamic else STAGES[stage_index()].size
        tile = 43
        inset = 14
        extent = size * tile + 2 * inset
        if rendered_size != size:
            rendered_size = size
            rendered_cells.clear()
            tile_images.clear()
            board.configure(width=extent, height=extent)
            board.delete("all")
            board.create_rectangle(2, 3, extent - 3, extent - 2, fill="#604236", outline="")
            board.create_rectangle(
                2, 2, extent - 4, extent - 5, fill="#ba7852", outline="#3a2939", width=2
            )
            board.create_rectangle(
                10, 10, extent - 11, extent - 11, fill="#483849", outline="#714e52"
            )
            for corner_x in (7, extent - 9):
                for corner_y in (7, extent - 9):
                    board.create_oval(
                        corner_x - 2,
                        corner_y - 2,
                        corner_x + 2,
                        corner_y + 2,
                        fill="#ffce81",
                        outline="#6c4538",
                    )
        probabilities = result.probabilities if result is not None and result.total else ()
        best = max(
            (
                p
                for i, p in enumerate(probabilities)
                if cells is not None and cells[i] == "unknown" and 0 < p < 1
            ),
            default=0,
        )
        patches = dict(observation.patches) if observation is not None else {}
        for index in range(size**2):
            row, col = divmod(index, size)
            x, y = inset + col * tile, inset + row * tile
            state = cells[index] if cells is not None else "unknown"
            probability = probabilities[index] if probabilities else None
            if pending and probability == 1:
                probability = None
            if index in aims:
                probability = 1.0
            recommended = index in aims or (
                not pending
                and not aims
                and state == "unknown"
                and probability is not None
                and (probability == 1 or 0 < probability == best)
            )
            if recommended:
                recommendations.append(index)
            palette = ("#f5ede0", "#d4efd4", "#a4d5aa", "#5eac81", "#28664f")
            level = min(4, int(probability / (best or 1) * 4)) if probability is not None else 0
            patch = patches.get(index)
            confirmed = index in aims or (
                probability == 1 and result is not None and bool(result.revealed & (1 << index))
            )
            key = (state, probability, recommended, confirmed, level, patch)
            if rendered_cells.get(index) == key:
                continue
            rendered_cells[index] = key
            tag = f"cell-{index}"
            board.delete(tag)
            tile_images.pop(index, None)
            fill, glint = (
                ("#586d9a", "#8298c1"),
                ("#437f87", "#6eacaa"),
                ("#6d6795", "#968bbb"),
            )[(row * 2 + col) % 3]
            if state == "blocked":
                fill, glint = "#3d504d", "#415552"
            elif state == "empty":
                fill, glint = "#443545", "#675063"
            elif state == "hit":
                fill, glint = "#74518c", "#ca9bdf"
            board.create_rectangle(
                x + 2,
                y + 2,
                x + tile - 2,
                y + tile - 2,
                fill=fill,
                outline="#30263c",
                width=2,
                tags=(tag,),
            )
            board.create_polygon(
                x + 5,
                y + 15,
                x + 5,
                y + 5,
                x + 21,
                y + 5,
                x + 13,
                y + 9,
                fill=glint,
                outline="",
                tags=(tag,),
            )
            board.create_polygon(
                x + 24,
                y + tile - 6,
                x + tile - 6,
                y + tile - 6,
                x + tile - 6,
                y + tile - 20,
                x + tile - 12,
                y + tile - 13,
                fill=glint,
                outline="",
                tags=(tag,),
            )
            cx, cy = x + tile / 2, y + tile / 2
            if state == "blocked":
                continue
            if patch is not None:
                tile_images[index] = tk.PhotoImage(master=board, data=patch, format="PPM")
                board.create_image(cx, cy, image=tile_images[index], tags=(tag,))
                continue
            if state != "unknown":
                board.create_text(
                    cx,
                    cy,
                    text="×" if state == "empty" else "◆",
                    fill="#fff0d4",
                    font=("TkDefaultFont", 13, "bold"),
                    tags=(tag,),
                )
                continue
            if probability is None:
                continue
            if recommended:
                cy += 7
                board.create_line(
                    cx + 5,
                    y + 18,
                    cx - 3,
                    y + 8,
                    fill="#392839",
                    width=5,
                    capstyle=tk.ROUND,
                    tags=(tag, "recommended"),
                )
                board.create_line(
                    cx + 5,
                    y + 18,
                    cx - 3,
                    y + 8,
                    fill="#dd9a63",
                    width=2,
                    capstyle=tk.ROUND,
                    tags=(tag, "recommended"),
                )
                board.create_polygon(
                    cx - 9,
                    y + 12,
                    cx - 4,
                    y + 5,
                    cx + 1,
                    y + 4,
                    cx + 6,
                    y + 8,
                    cx,
                    y + 8,
                    cx - 5,
                    y + 13,
                    fill="#e5ecff",
                    outline="#392839",
                    tags=(tag, "recommended"),
                )
            badge = "#f8c46b" if probability == 1 else palette[level]
            ink = "#fff6e5" if level == 4 and probability < 1 else "#262337"
            # Draw a capsule with semicircular ends, sized to keep labels inside the tile.
            for width, height, color in ((34, 17, "#30263c"), (31, 14, badge)):
                half_w, half_h = width / 2, height / 2
                board.create_rectangle(
                    cx - half_w + half_h,
                    cy - half_h,
                    cx + half_w - half_h,
                    cy + half_h,
                    fill=color,
                    outline="",
                    tags=(tag,),
                )
                for end_x in (cx - half_w + half_h, cx + half_w - half_h):
                    board.create_oval(
                        end_x - half_h,
                        cy - half_h,
                        end_x + half_h,
                        cy + half_h,
                        fill=color,
                        outline="",
                        tags=(tag,),
                    )
            if confirmed:
                label = "100%"
            elif dynamic and probability < 0.005:
                label = "<1%"
            elif probability >= 0.995:
                # A modeled placement can be forced even when an observation is wrong.
                label = "Cao"
            else:
                label = f"{probability:.0%}"
            board.create_text(
                cx, cy, text=label, fill=ink, font=("TkDefaultFont", 9, "bold"), tags=(tag,)
            )

        return tuple(recommendations)

    def show_set(_event: tk.Event[ttk.Combobox] | None = None) -> None:
        stage = STAGES[stage_index()]
        summary.configure(
            text=f"Bảng {stage.size} × {stage.size} · {stage.cost} cuốc mỗi ô"
            if stage_picker.get().isdigit()
            else "Chờ nhận diện màn và vật phẩm"
        )
        for widget in items.winfo_children():
            widget.destroy()
        inventory_images.clear()
        selected = set_picker.current()
        shapes = (
            observation.remaining
            if observation is not None and observation.remaining is not None
            else stage.sets[selected]
            if selected >= 0
            else ()
        )
        if observation is not None and observation.yellow:
            estimate_note = "Màn ước tính · " if observation.stage_estimated else ""
            summary.configure(
                text=f"{estimate_note}Bàn 7 × 7 · {observation.cells.count('unknown')} ô vàng · {len(observation.aims)} dấu radar · Tự dùng radar trong game"
            )
            shapes = ()
        if observation is not None and observation.icons:
            for data in observation.icons:
                image = tk.PhotoImage(master=items, data=data, format="PPM")
                inventory_images.append(image)
                ttk.Label(items, image=image).pack(side="left", padx=(0, 3))
            count = (
                len(observation.shadows)
                if observation.yellow
                else sum(count for _, _, count in shapes)
            )
            ttk.Label(items, text=f"Còn {count} món").pack(
                side="left",
                padx=6,
            )
        for width, height, count in () if inventory_images else shapes:
            icon = tk.Canvas(
                items,
                width=12 * height + 2,
                height=12 * width + 2,
                background="#143835",
                highlightthickness=0,
            )
            icon.create_rectangle(
                2,
                2,
                12 * height - 1,
                12 * width - 1,
                fill="#c9a26a",
                outline="#f0d39c",
            )
            for y in range(width):
                for x in range(height):
                    icon.create_oval(
                        x * 12 + 5, y * 12 + 5, x * 12 + 8, y * 12 + 8, fill="#785839", outline=""
                    )
            icon.pack(side="left")
            ttk.Label(items, text=f"{width}×{height} · {count} món").pack(
                side="left",
                padx=(4, 12),
            )
        draw(displayed)

    def show_stage(_event: tk.Event[ttk.Combobox] | None = None) -> None:
        nonlocal manual
        manual = stage_picker.get().isdigit()
        if manual:
            stage = STAGES[stage_index()]
            set_picker.configure(
                values=[str(i) for i in range(1, len(stage.sets) + 1)],
                state="readonly",
            )
            set_picker.current(0)
        else:
            set_picker.set("")
            set_picker.configure(state="disabled")
        show_set()

    def finish(message: str, outcome: str = "stopped") -> None:
        nonlocal active, cells, job, displayed, observation, recovering
        active = False
        stop.set()
        assistant.close()
        cancel.set()
        if job is not None:
            calculation.emit("discarded", reason=outcome)
        assistant.trace.close(outcome)
        cells = None
        displayed = None
        observation = None
        recovering = False
        job = None
        toggle.configure(text="Bắt đầu", style="Accent.TButton")
        on_tracking_changed()
        stage_picker.configure(state="readonly")
        if not manual:
            stage_picker.set("Tự động")
        show_stage()
        status.configure(text=message)

    def poll() -> None:
        try:
            update_board()
        except Exception as error:  # noqa: BLE001 - report callback failures before stopping
            assistant.trace.error(
                "ui",
                error,
                frame=observation.stamp.frame if observation and observation.stamp else None,
            )
            finish(f"Lỗi hiển thị Treasure Hunt: {type(error).__name__}", "ui_error")

    def update_board() -> None:
        nonlocal \
            cells, \
            job, \
            cancel, \
            poll_id, \
            displayed, \
            observation, \
            recovering, \
            revision, \
            calculation
        poll_id = None
        if not active:
            return
        latest = observation
        received = False
        try:
            while True:
                event = events.get_nowait()
                if isinstance(event, str):
                    finish(event, "capture_error")
                    return
                if received:
                    assistant.trace.emit(
                        "coalesced", frame=latest.stamp.frame if latest and latest.stamp else None
                    )
                latest = event
                received = True
        except Empty:
            pass
        update = assistant.exchange.revision if assistant.exchange else ""
        refreshed = bool(latest and latest.yellow and update != revision and not recovering)
        revision = update
        if refreshed or (received and (latest != observation or recovering)):
            cancel.set()
            if job is not None:
                calculation.emit("discarded", reason="superseded", queued=job.cancel())
            job = None
            cancel = Event()
            if latest is None:
                # Keep the painted board while the capture recovers.
                recovering = True
                draw(displayed, pending=True)
                status.configure(text="Đang tìm lại bảng đào…")
                poll_id = tab.after(40, poll)
                return
            recovering = False
            preview = monotonic()
            calculation = Calculation(
                assistant.trace,
                calculation.number + 1,
                latest.stamp,
                preview,
                refreshed and not received,
            )
            calculation.emit("ui_update", refresh=calculation.refresh)
            configuration_changed = (
                latest.yellow
                or observation is None
                or observation.yellow
                or (
                    latest.stage,
                    latest.item_set,
                    latest.remaining,
                )
                != (observation.stage, observation.item_set, observation.remaining)
            )
            observation = latest
            cells = latest.cells
            if configuration_changed:
                displayed = None
                if latest.yellow:
                    stage_picker.set(str(latest.stage) if latest.stage else "Tự động")
                    set_picker.set("")
                elif latest.stage is not None:
                    stage_picker.current(latest.stage - 1)
                    stage = STAGES[latest.stage - 1]
                    set_picker.configure(values=[str(i) for i in range(1, len(stage.sets) + 1)])
                    if latest.item_set is None:
                        set_picker.set("")
                    else:
                        set_picker.current(latest.item_set)
                show_set()
            hints = draw(displayed, pending=True)
            calculation.drawn(preview, pending=True, radar=bool(latest.aims), recommended=hints)
            stage = STAGES[stage_index()]
            selected = set_picker.current()
            shapes = (
                stage.sets[selected]
                if manual and latest.stage is None and selected >= 0
                else latest.remaining
            )
            if latest.yellow:
                if latest.shadows:
                    calculation.queued = monotonic()
                    job = executor.submit(
                        calculation.run, partial(assistant.predict, latest, cancel)
                    )
                    status.configure(text="Đang ước tính theo bóng và mẫu đã học…")
                else:
                    calculation.emit("skipped", reason="no_shadows")
                    status.configure(text="Không còn bóng · Chờ bàn tiếp theo…")
            elif shapes is None:
                calculation.emit("skipped", reason="missing_shapes")
                status.configure(text="Đang xác nhận bộ vật phẩm còn lại từ game…")
            elif not shapes:
                calculation.emit("skipped", reason="complete")
                status.configure(text="Đã tìm hết vật phẩm · Đang chờ màn tiếp theo…")
            else:
                legacy = partial(
                    solve, stage.size, shapes, cells, cancel=cancel, joined=latest.joined
                )

                def solve_legacy(
                    stats: dict[str, object], compute: Callable[[], Result] = legacy
                ) -> Result:
                    result = compute()
                    stats.update(method="legacy", layouts=result.total)
                    return result

                calculation.emit("legacy_input", size=stage.size, shapes=shapes)
                calculation.queued = monotonic()
                job = executor.submit(calculation.run, solve_legacy)
                status.configure(text="Đang tính tỷ lệ mới…")
        if job is not None and job.done():
            try:
                result = job.result()
            except Exception as error:  # noqa: BLE001 - report background solver failures in the tab
                finish(f"Lỗi tính tỷ lệ: {error}", "solver_error")
                return
            job = None
            displayed = result
            drawing = monotonic()
            hints = draw(result)
            calculation.drawn(drawing, pending=False, recommended=hints)
            if observation is not None and observation.yellow:
                message = "Ước tính" if result.total else "Chưa đủ dữ liệu · Chỉ hiện radar"
                status.configure(text=f"{message} · {assistant.status()}")
            else:
                status.configure(
                    text=(
                        f"Đang theo dõi · {cells.count('empty') + cells.count('hit')} ô đã mở"
                        if result.total and cells is not None
                        else "Bảng chưa khớp bộ vật phẩm đã chọn."
                    )
                )
        poll_id = tab.after(40, poll)

    def stop_tracking() -> None:
        nonlocal poll_id
        if active:
            if poll_id is not None:
                tab.after_cancel(poll_id)
                poll_id = None
            finish("Đã dừng theo dõi.")

    def stop_for_update() -> None:
        nonlocal drained
        stop_tracking()
        # The single solver thread may still be unwinding a cancelled calculation.
        if capture is not None and drained is None:
            drained = executor.submit(lambda: None)

    def idle() -> bool:
        return (
            (capture is None or not capture.is_alive())
            and (drained is None or drained.done())
            and not assistant.trace.worker.is_alive()
        )

    def toggle_tracking() -> None:
        nonlocal capture, stop, events, active, poll_id, assistant, calculation, revision
        if active:
            stop_tracking()
            return
        if not can_start():
            return
        if sys.platform != "win32":
            status.configure(text="Theo dõi WGC cần Windows và LDPlayer.")
            return
        if not idle():
            status.configure(text="Đang đóng phiên ghi hình trước…")
            return
        stage = STAGES[stage_index()]
        events = SimpleQueue()
        stop = Event()
        active = True
        stage_picker.configure(state="disabled")
        set_picker.configure(state="disabled")
        toggle.configure(text="Dừng", style="Stop.TButton")
        on_tracking_changed()
        status.configure(text="Đang tìm bảng đào trên LDPlayer…")
        selected = get_target()
        trace = Trace(
            data_root() / "treasure_hunt" / "output",
            transient=True,
            backend="wgc",
            stage=stage_picker.get(),
            pid=selected.pid if selected else None,
            hwnd=selected.hwnd if selected else None,
        )
        if on_report is not None and trace.report is not None:
            on_report(trace.report)
        assistant = Assistant(data_root(), trace)
        calculation = Calculation(trace, 0, None, 0.0, False)
        revision = ""

        def publish(value: BoardObservation | None) -> None:
            assistant.observe(value)
            events.put(value)

        def capture_board() -> None:
            try:
                with pin_ldplayer(selected):
                    track(open_source(), stage.size, stop, publish, reopen=open_source, trace=trace)
            except Exception as error:  # noqa: BLE001 - report capture failures in the tab
                trace.error("capture", error)
                events.put(f"Lỗi theo dõi: {error}")

        capture = Thread(target=capture_board, name="treasure-capture", daemon=True)
        capture.start()
        poll_id = tab.after(40, poll)

    def destroy(event: tk.Event[ttk.Frame]) -> None:
        if event.widget is tab:
            stop.set()
            assistant.close()
            cancel.set()
            assistant.trace.close("destroyed")
            if assistant.trace.worker.is_alive():
                assistant.trace.worker.join(timeout=0.4)
            if poll_id is not None:
                tab.after_cancel(poll_id)
            executor.shutdown(wait=False, cancel_futures=True)

    toggle = ttk.Button(controls, text="Bắt đầu", command=toggle_tracking, style="Accent.TButton")
    toggle.pack(side="left", padx=(8, 0))
    stage_picker.bind("<<ComboboxSelected>>", show_stage)
    set_picker.bind("<<ComboboxSelected>>", show_set)
    tab.bind("<Destroy>", destroy, add="+")
    show_stage()

    def is_tracking() -> bool:
        return active

    return is_tracking, toggle, stop_for_update, idle
