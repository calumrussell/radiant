mod api;
mod app;
mod ui;

use anyhow::Result;
use app::App;
use crossterm::{
    event::{self, DisableMouseCapture, EnableMouseCapture, Event, KeyCode, KeyEventKind, KeyModifiers},
    execute,
    terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen},
};
use ratatui::{backend::CrosstermBackend, Terminal};
use std::{env, io, time::Duration};

#[tokio::main]
async fn main() -> Result<()> {
    let base_url = env::var("RADIANT_URL").unwrap_or_else(|_| "http://localhost:8080".to_string());

    // Setup terminal
    enable_raw_mode()?;
    let mut stdout = io::stdout();
    execute!(stdout, EnterAlternateScreen, EnableMouseCapture)?;
    let backend = CrosstermBackend::new(stdout);
    let mut terminal = Terminal::new(backend)?;

    // Create app and run
    let mut app = App::new(base_url);
    let res = run_app(&mut terminal, &mut app).await;

    // Restore terminal
    disable_raw_mode()?;
    execute!(
        terminal.backend_mut(),
        LeaveAlternateScreen,
        DisableMouseCapture
    )?;
    terminal.show_cursor()?;

    if let Err(err) = res {
        eprintln!("Error: {err:?}");
    }

    Ok(())
}

async fn run_app<B: ratatui::backend::Backend>(
    terminal: &mut Terminal<B>,
    app: &mut App,
) -> Result<()> {
    // Initial fetch
    app.refresh().await;

    loop {
        terminal.draw(|f| ui::draw(f, app))?;

        // Poll for events with timeout to allow periodic refresh
        if event::poll(Duration::from_millis(500))? {
            if let Event::Key(key) = event::read()? {
                if key.kind == KeyEventKind::Press {
                    match app.mode {
                        app::Mode::Normal => match key.code {
                            KeyCode::Char('q') => return Ok(()),
                            KeyCode::Char('j') | KeyCode::Down => app.scroll_down(),
                            KeyCode::Char('k') | KeyCode::Up => app.scroll_up(),
                            KeyCode::Char('g') | KeyCode::Home => app.scroll_to_top(),
                            KeyCode::Enter => app.select_task(),
                            KeyCode::Char('r') => app.refresh().await,
                            KeyCode::Char('n') => app.start_new_task(),
                            KeyCode::Char('m') => app.start_message(),
                            KeyCode::Char('a') => app.approve_plan().await,
                            KeyCode::Char('d') => app.delete_task().await,
                            KeyCode::Esc => app.back(),
                            KeyCode::Tab => {
                                if key.modifiers.contains(KeyModifiers::SHIFT) {
                                    app.prev_pane();
                                } else {
                                    app.next_pane();
                                }
                            }
                            KeyCode::BackTab => app.prev_pane(),
                            _ => {}
                        },
                        app::Mode::Input => match key.code {
                            KeyCode::Enter => app.submit_input().await,
                            KeyCode::Esc => app.cancel_input(),
                            KeyCode::Char('o') if key.modifiers.contains(KeyModifiers::CONTROL) => {
                                // Ctrl+O for newline (like nano)
                                app.input.push('\n');
                            }
                            KeyCode::Char(c) => app.input.push(c),
                            KeyCode::Backspace => {
                                app.input.pop();
                            }
                            _ => {}
                        },
                    }
                }
            }
        } else {
            // Timeout - refresh data
            app.refresh().await;
        }
    }
}
