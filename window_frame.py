"""WinForms support for the integrated BenchView title bar (pywebview 6)."""


def attach(window):
    # The CLR is loaded by pywebview just before this event, on the UI thread.
    def prepare():
        from System import Action
        from System.Drawing import Rectangle, Size
        from System.Windows.Forms import Control, Cursor, FormWindowState, MouseButtons, Screen, Timer

        form = window.native
        normal, maximum = FormWindowState.Normal, FormWindowState.Maximized
        timer = Timer()
        timer.Interval = 15
        origin = rect = edge = None

        def maximize():
            # Borderless WinForms windows normally cover the taskbar. Use the
            # work area relative to whichever monitor currently owns the form.
            screen = Screen.FromControl(form)
            area, bounds = screen.WorkingArea, screen.Bounds
            form.MaximizedBounds = Rectangle(area.X - bounds.X, area.Y - bounds.Y,
                                             area.Width, area.Height)
            form.WindowState = maximum

        def move_resize(sender, args):
            nonlocal rect, origin
            if Control.MouseButtons != MouseButtons.Left or form.IsDisposed:
                timer.Stop()
                return
            point = Cursor.Position
            dx, dy = point.X - origin.X, point.Y - origin.Y
            if edge == 'move':
                if form.WindowState == maximum:
                    if max(abs(dx), abs(dy)) < 5:
                        return
                    # Keep the same point on the title bar under the cursor.
                    anchor = (origin.X - rect.X) / rect.Width
                    offset = origin.Y - rect.Y
                    form.WindowState = normal
                    form.SetBounds(point.X - round(anchor * form.Width), point.Y - offset,
                                   form.Width, form.Height)
                    rect, origin = form.Bounds, point
                    return
                form.SetBounds(rect.X + dx, rect.Y + dy, rect.Width, rect.Height)
                return
            # Native pixels preserve the opposite edge under DPI or browser zoom.
            left, top, right, bottom = rect.Left, rect.Top, rect.Right, rect.Bottom
            size = form.MinimumSize
            if 'w' in edge:
                left = min(left + dx, right - size.Width)
            if 'e' in edge:
                right = max(right + dx, left + size.Width)
            if 'n' in edge:
                top = min(top + dy, bottom - size.Height)
            if 's' in edge:
                bottom = max(bottom + dy, top + size.Height)
            form.SetBounds(left, top, right - left, bottom - top)

        def handle(command):
            nonlocal origin, rect, edge
            timer.Stop()
            if command == 'minimize':
                form.WindowState = FormWindowState.Minimized
            elif command == 'toggle':
                if form.WindowState == maximum:
                    form.WindowState = normal
                else:
                    maximize()
            elif command == 'move' or (form.WindowState == normal and
                                       command in ('n','s','w','e','nw','ne','sw','se')):
                edge, origin, rect = command, Cursor.Position, form.Bounds
                timer.Start()

        def command_changed(event, key, value):
            if key == 'windowCommand' and isinstance(value, dict) and not form.IsDisposed:
                form.BeginInvoke(Action(lambda: handle(value.get('name'))))

        timer.Tick += move_resize
        form.FormClosed += lambda *_: timer.Dispose()
        window.state += command_changed
        window.events.restored += lambda: set_maximized(False)
        window.events.maximized += lambda: set_maximized(True)
        # Ensure Restore is usable even on displays smaller than 1440 × 940.
        work = Screen.FromControl(form).WorkingArea
        form.Size = Size(min(form.Width, round(work.Width * .90)),
                         min(form.Height, round(work.Height * .90)))
        maximize()

    def set_maximized(value):
        window.state.maximized = value

    window.state.desktopFrame = True
    window.state.maximized = True
    window.events.before_show += prepare
