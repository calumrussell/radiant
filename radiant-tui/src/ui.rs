use ratatui::{
    layout::{Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Clear, List, ListItem, Paragraph, Scrollbar, ScrollbarOrientation, ScrollbarState, Wrap},
    Frame,
};

use crate::app::{App, DetailPane, InputPurpose, Mode, View};

pub fn draw(f: &mut Frame, app: &App) {
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Length(3), // Header
            Constraint::Min(0),    // Main content
            Constraint::Length(3), // Status/help bar
        ])
        .split(f.area());

    draw_header(f, chunks[0], app);

    match app.view {
        View::TaskList => draw_task_list(f, chunks[1], app),
        View::TaskDetail => draw_task_detail(f, chunks[1], app),
        View::SubtaskDetail => draw_subtask_detail(f, chunks[1], app),
    }

    draw_status_bar(f, chunks[2], app);

    // Draw input popup if in input mode
    if app.mode == Mode::Input {
        draw_input_popup(f, app);
    }
}

fn draw_header(f: &mut Frame, area: Rect, app: &App) {
    let title = match app.view {
        View::TaskList => format!(" Radiant - {} tasks ", app.tasks.len()),
        View::TaskDetail => {
            if let Some(detail) = &app.selected_detail {
                format!(" Task: {} ", &detail.id[..8.min(detail.id.len())])
            } else {
                " Task Detail ".to_string()
            }
        }
        View::SubtaskDetail => {
            if let Some(st) = app.get_selected_subtask() {
                format!(" Subtask: {} ", &st.id[..8.min(st.id.len())])
            } else {
                " Subtask Detail ".to_string()
            }
        }
    };

    let block = Block::default()
        .title(title)
        .borders(Borders::ALL)
        .border_style(Style::default().fg(Color::Cyan));

    f.render_widget(block, area);
}

fn status_color(status: &str) -> Color {
    match status {
        "running" => Color::Yellow,
        "waiting_for_input" => Color::Magenta,
        "completed" => Color::Green,
        _ => Color::White,
    }
}

fn status_icon(status: &str) -> &'static str {
    match status {
        "running" => "⏳",
        "waiting_for_input" => "❓",
        "completed" => "✅",
        _ => "•",
    }
}

fn pane_border_style(pane: DetailPane, current: DetailPane) -> Style {
    if pane == current {
        Style::default().fg(Color::Cyan)
    } else {
        Style::default().fg(Color::DarkGray)
    }
}

fn draw_task_list(f: &mut Frame, area: Rect, app: &App) {
    let items: Vec<ListItem> = app
        .tasks
        .iter()
        .enumerate()
        .map(|(i, task)| {
            let icon = status_icon(&task.status);
            let phase = task.phase.as_deref().unwrap_or("-");
            let question = if task.question.len() > 60 {
                format!("{}...", &task.question[..57])
            } else {
                task.question.clone()
            };

            let style = if Some(i) == app.selected_task {
                Style::default()
                    .fg(Color::Black)
                    .bg(status_color(&task.status))
                    .add_modifier(Modifier::BOLD)
            } else {
                Style::default().fg(status_color(&task.status))
            };

            let content = Line::from(vec![
                Span::raw(format!("{} ", icon)),
                Span::styled(format!("[{}] ", &task.id[..8.min(task.id.len())]), Style::default().fg(Color::DarkGray)),
                Span::styled(format!("{:<15} ", phase), Style::default().fg(Color::Cyan)),
                Span::raw(question),
            ]);

            ListItem::new(content).style(style)
        })
        .collect();

    let list = List::new(items)
        .block(Block::default().borders(Borders::ALL).title(" Tasks "))
        .highlight_style(Style::default().add_modifier(Modifier::BOLD));

    f.render_widget(list, area);
}

fn draw_task_detail(f: &mut Frame, area: Rect, app: &App) {
    let Some(detail) = &app.selected_detail else {
        return;
    };

    // Determine layout based on whether we have a result/error to show
    let has_result = detail.result.is_some() || detail.error.is_some();

    let chunks = if has_result {
        Layout::default()
            .direction(Direction::Vertical)
            .constraints([
                Constraint::Length(12), // Task info (increased for pending questions)
                Constraint::Length(12), // Plan
                Constraint::Min(8),     // Subtasks
                Constraint::Length(12), // Result/Error
            ])
            .split(area)
    } else {
        Layout::default()
            .direction(Direction::Vertical)
            .constraints([
                Constraint::Length(14), // Task info (increased for pending questions)
                Constraint::Length(14), // Plan
                Constraint::Min(0),     // Subtasks
            ])
            .split(area)
    };

    // Task info section
    let info_lines = vec![
        Line::from(vec![
            Span::styled("Status: ", Style::default().fg(Color::Gray)),
            Span::styled(
                format!("{} {}", status_icon(&detail.status), &detail.status),
                Style::default().fg(status_color(&detail.status)),
            ),
        ]),
        Line::from(vec![
            Span::styled("Phase: ", Style::default().fg(Color::Gray)),
            Span::styled(
                detail.phase.as_deref().unwrap_or("-"),
                Style::default().fg(Color::Cyan),
            ),
        ]),
        Line::from(""),
        Line::from(vec![
            Span::styled("Question: ", Style::default().fg(Color::Gray)),
        ]),
        Line::from(detail.question.clone()),
    ];

    // Add pending question if exists
    let mut info_lines = info_lines;
    if let Some(pq) = &detail.pending_question {
        info_lines.push(Line::from(""));
        info_lines.push(Line::from(vec![
            Span::styled("❓ Pending Question:", Style::default().fg(Color::Magenta).add_modifier(Modifier::BOLD)),
        ]));
        // Add each line of the pending question separately so wrapping works
        for line in pq.lines() {
            info_lines.push(Line::from(vec![
                Span::styled(line, Style::default().fg(Color::Magenta)),
            ]));
        }
    }

    let info = Paragraph::new(info_lines.clone())
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(format!(" Info ({} lines) ", info_lines.len()))
                .border_style(pane_border_style(DetailPane::Info, app.detail_pane)),
        )
        .scroll((app.info_scroll, 0))
        .wrap(Wrap { trim: true });

    f.render_widget(info, chunks[0]);

    // Scrollbar for info
    if app.detail_pane == DetailPane::Info && info_lines.len() > 10 {
        let mut scrollbar_state = ScrollbarState::new(info_lines.len()).position(app.info_scroll as usize);
        let scrollbar = Scrollbar::new(ScrollbarOrientation::VerticalRight);
        f.render_stateful_widget(scrollbar, chunks[0], &mut scrollbar_state);
    }

    // Plan section with scroll
    let plan_text = detail.plan.as_deref().unwrap_or("No plan yet");
    let plan_lines: Vec<&str> = plan_text.lines().collect();
    let plan = Paragraph::new(plan_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(format!(" Plan ({} lines) ", plan_lines.len()))
                .border_style(pane_border_style(DetailPane::Plan, app.detail_pane)),
        )
        .scroll((app.plan_scroll, 0))
        .wrap(Wrap { trim: true });

    f.render_widget(plan, chunks[1]);

    // Scrollbar for plan
    if app.detail_pane == DetailPane::Plan && plan_lines.len() > 10 {
        let mut scrollbar_state = ScrollbarState::new(plan_lines.len()).position(app.plan_scroll as usize);
        let scrollbar = Scrollbar::new(ScrollbarOrientation::VerticalRight);
        f.render_stateful_widget(scrollbar, chunks[1], &mut scrollbar_state);
    }

    // Subtasks section
    if !detail.subtasks.is_empty() {
        let items: Vec<ListItem> = detail
            .subtasks
            .iter()
            .enumerate()
            .map(|(i, st)| {
                let icon = status_icon(&st.status);
                let question = if st.question.len() > 70 {
                    format!("{}...", &st.question[..67])
                } else {
                    st.question.clone()
                };

                let style = if Some(i) == app.selected_subtask {
                    Style::default()
                        .fg(Color::Black)
                        .bg(status_color(&st.status))
                } else {
                    Style::default().fg(status_color(&st.status))
                };

                let mut lines = vec![Line::from(vec![
                    Span::raw(format!("{} ", icon)),
                    Span::styled(
                        format!("[{}] ", &st.id[..8.min(st.id.len())]),
                        Style::default().fg(Color::DarkGray),
                    ),
                    Span::raw(question),
                ])];

                // Show result if completed
                if let Some(result) = &st.result {
                    // Show first few lines of result
                    for line in result.lines().take(2) {
                        let preview = if line.len() > 70 {
                            format!("  → {}...", &line[..67])
                        } else {
                            format!("  → {}", line)
                        };
                        lines.push(Line::from(Span::styled(preview, Style::default().fg(Color::DarkGray))));
                    }
                }

                // Show error if present
                if let Some(error) = &st.error {
                    let preview = if error.len() > 70 {
                        format!("  ✗ {}...", &error[..67])
                    } else {
                        format!("  ✗ {}", error)
                    };
                    lines.push(Line::from(Span::styled(preview, Style::default().fg(Color::Red))));
                }

                ListItem::new(lines).style(style)
            })
            .collect();

        let subtask_title = format!(" Subtasks ({}) ", detail.subtasks.len());
        let list = List::new(items)
            .block(
                Block::default()
                    .borders(Borders::ALL)
                    .title(subtask_title)
                    .border_style(pane_border_style(DetailPane::Subtasks, app.detail_pane)),
            );

        f.render_widget(list, chunks[2]);
    } else {
        let empty = Paragraph::new("No subtasks")
            .block(
                Block::default()
                    .borders(Borders::ALL)
                    .title(" Subtasks ")
                    .border_style(pane_border_style(DetailPane::Subtasks, app.detail_pane)),
            );
        f.render_widget(empty, chunks[2]);
    }

    // Show result or error in dedicated section with scroll
    if has_result {
        let result_area = chunks[3];
        if let Some(error) = &detail.error {
            let error_lines: Vec<&str> = error.lines().collect();
            let error_widget = Paragraph::new(error.as_str())
                .block(
                    Block::default()
                        .borders(Borders::ALL)
                        .title(format!(" Error ({} lines) ", error_lines.len()))
                        .border_style(
                            if app.detail_pane == DetailPane::Result {
                                Style::default().fg(Color::Red)
                            } else {
                                Style::default().fg(Color::DarkGray)
                            }
                        ),
                )
                .scroll((app.result_scroll, 0))
                .wrap(Wrap { trim: true });
            f.render_widget(error_widget, result_area);
        } else if let Some(result) = &detail.result {
            let result_lines: Vec<&str> = result.lines().collect();
            let result_widget = Paragraph::new(result.as_str())
                .block(
                    Block::default()
                        .borders(Borders::ALL)
                        .title(format!(" Result ({} lines) ", result_lines.len()))
                        .border_style(
                            if app.detail_pane == DetailPane::Result {
                                Style::default().fg(Color::Green)
                            } else {
                                Style::default().fg(Color::DarkGray)
                            }
                        ),
                )
                .scroll((app.result_scroll, 0))
                .wrap(Wrap { trim: true });
            f.render_widget(result_widget, result_area);

            // Scrollbar for result
            if app.detail_pane == DetailPane::Result && result_lines.len() > 8 {
                let mut scrollbar_state = ScrollbarState::new(result_lines.len()).position(app.result_scroll as usize);
                let scrollbar = Scrollbar::new(ScrollbarOrientation::VerticalRight);
                f.render_stateful_widget(scrollbar, result_area, &mut scrollbar_state);
            }
        }
    }
}

fn draw_subtask_detail(f: &mut Frame, area: Rect, app: &App) {
    let Some(subtask) = app.get_selected_subtask() else {
        return;
    };

    // Build content with all subtask information
    let mut lines: Vec<Line> = vec![];

    // Header info
    lines.push(Line::from(vec![
        Span::styled("ID: ", Style::default().fg(Color::Gray)),
        Span::raw(&subtask.id),
    ]));
    lines.push(Line::from(vec![
        Span::styled("Status: ", Style::default().fg(Color::Gray)),
        Span::styled(
            format!("{} {}", status_icon(&subtask.status), &subtask.status),
            Style::default().fg(status_color(&subtask.status)),
        ),
    ]));
    lines.push(Line::from(""));

    // Prompt/Question section
    lines.push(Line::from(Span::styled(
        "━━━ PROMPT ━━━",
        Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD),
    )));
    lines.push(Line::from(""));
    for line in subtask.question.lines() {
        lines.push(Line::from(line.to_string()));
    }
    lines.push(Line::from(""));

    // Result section
    if let Some(result) = &subtask.result {
        lines.push(Line::from(Span::styled(
            "━━━ RESULT ━━━",
            Style::default().fg(Color::Green).add_modifier(Modifier::BOLD),
        )));
        lines.push(Line::from(""));
        for line in result.lines() {
            lines.push(Line::from(line.to_string()));
        }
        lines.push(Line::from(""));
    }

    // Error section
    if let Some(error) = &subtask.error {
        lines.push(Line::from(Span::styled(
            "━━━ ERROR ━━━",
            Style::default().fg(Color::Red).add_modifier(Modifier::BOLD),
        )));
        lines.push(Line::from(""));
        for line in error.lines() {
            lines.push(Line::from(Span::styled(
                line.to_string(),
                Style::default().fg(Color::Red),
            )));
        }
    }

    let total_lines = lines.len();
    let paragraph = Paragraph::new(lines)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(format!(" Subtask Detail ({} lines) ", total_lines))
                .border_style(Style::default().fg(Color::Cyan)),
        )
        .scroll((app.subtask_scroll, 0))
        .wrap(Wrap { trim: false });

    f.render_widget(paragraph, area);

    // Scrollbar
    if total_lines > area.height as usize {
        let mut scrollbar_state = ScrollbarState::new(total_lines).position(app.subtask_scroll as usize);
        let scrollbar = Scrollbar::new(ScrollbarOrientation::VerticalRight);
        f.render_stateful_widget(scrollbar, area, &mut scrollbar_state);
    }
}

fn draw_status_bar(f: &mut Frame, area: Rect, app: &App) {
    let help_text = match app.view {
        View::TaskList => "j/k: navigate | g: top | Enter: select | n: new task | r: refresh | q: quit",
        View::TaskDetail => "j/k: scroll | g: top | Tab: pane | Enter: expand | Esc: back | m: msg | a: approve | q: quit",
        View::SubtaskDetail => "j/k: scroll | g: top | Esc: back | q: quit",
    };

    let pane_indicator = match app.view {
        View::TaskList => String::new(),
        View::TaskDetail => {
            let pane_name = match app.detail_pane {
                DetailPane::Info => "Info",
                DetailPane::Plan => "Plan",
                DetailPane::Subtasks => "Subtasks",
                DetailPane::Result => "Result",
            };
            format!("[{}] ", pane_name)
        }
        View::SubtaskDetail => "[Subtask] ".to_string(),
    };

    let status = if let Some(msg) = &app.status_message {
        format!("{}{} | {}", pane_indicator, msg, help_text)
    } else {
        format!("{}{}", pane_indicator, help_text)
    };

    let paragraph = Paragraph::new(status)
        .style(Style::default().fg(Color::White).bg(Color::DarkGray))
        .block(Block::default());

    f.render_widget(paragraph, area);
}

fn draw_input_popup(f: &mut Frame, app: &App) {
    let title = match app.input_purpose {
        Some(InputPurpose::NewTask) => " New Task ",
        Some(InputPurpose::Message) => " Send Message ",
        None => " Input ",
    };

    let area = centered_rect(60, 20, f.area());
    f.render_widget(Clear, area);

    let input = Paragraph::new(app.input.as_str())
        .style(Style::default().fg(Color::Yellow))
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(title)
                .border_style(Style::default().fg(Color::Cyan)),
        )
        .wrap(Wrap { trim: false });

    f.render_widget(input, area);

    // Show cursor - calculate position accounting for newlines and wrapping
    let inner_width = area.width.saturating_sub(2) as usize; // -2 for borders

    // Split by newlines and calculate cursor position
    let lines: Vec<&str> = app.input.split('\n').collect();
    let last_line = lines.last().unwrap_or(&"");
    let last_line_chars = last_line.chars().count();

    // Count total lines (including wrapped lines)
    let mut total_rows: u16 = 0;
    for (i, line) in lines.iter().enumerate() {
        if i < lines.len() - 1 {
            // For all lines except the last, count wrapped rows
            let line_chars = line.chars().count();
            total_rows += ((line_chars / inner_width.max(1)) + 1) as u16;
        }
    }
    // Add wrapped rows for the last line
    total_rows += (last_line_chars / inner_width.max(1)) as u16;

    let cursor_y = area.y + 1 + total_rows;
    let cursor_x = area.x + 1 + (last_line_chars % inner_width.max(1)) as u16;
    f.set_cursor_position((cursor_x, cursor_y));
}

fn centered_rect(percent_x: u16, percent_y: u16, r: Rect) -> Rect {
    let popup_layout = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Percentage((100 - percent_y) / 2),
            Constraint::Percentage(percent_y),
            Constraint::Percentage((100 - percent_y) / 2),
        ])
        .split(r);

    Layout::default()
        .direction(Direction::Horizontal)
        .constraints([
            Constraint::Percentage((100 - percent_x) / 2),
            Constraint::Percentage(percent_x),
            Constraint::Percentage((100 - percent_x) / 2),
        ])
        .split(popup_layout[1])[1]
}
