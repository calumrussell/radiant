use crate::api::{ApiClient, Task, TaskDetail};

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Mode {
    Normal,
    Input,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum InputPurpose {
    NewTask,
    Message,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum View {
    TaskList,
    TaskDetail,
    SubtaskDetail,
}

// Which pane is focused in detail view
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub enum DetailPane {
    #[default]
    Info,
    Plan,
    Subtasks,
    Result,
}

pub struct App {
    pub client: ApiClient,
    pub tasks: Vec<Task>,
    pub selected_task: Option<usize>,
    pub selected_detail: Option<TaskDetail>,
    pub mode: Mode,
    pub view: View,
    pub input: String,
    pub input_purpose: Option<InputPurpose>,
    pub status_message: Option<String>,
    pub show_subtasks: bool,
    pub selected_subtask: Option<usize>,
    // Scroll offsets for each pane
    pub info_scroll: u16,
    pub plan_scroll: u16,
    pub result_scroll: u16,
    pub detail_pane: DetailPane,
    // Subtask detail view
    pub subtask_scroll: u16,
}

impl App {
    pub fn new(base_url: String) -> Self {
        Self {
            client: ApiClient::new(base_url),
            tasks: Vec::new(),
            selected_task: None,
            selected_detail: None,
            mode: Mode::Normal,
            view: View::TaskList,
            input: String::new(),
            input_purpose: None,
            status_message: None,
            show_subtasks: true,
            selected_subtask: None,
            info_scroll: 0,
            plan_scroll: 0,
            result_scroll: 0,
            detail_pane: DetailPane::default(),
            subtask_scroll: 0,
        }
    }

    pub async fn refresh(&mut self) {
        match self.client.list_tasks().await {
            Ok(tasks) => {
                self.tasks = tasks;
                if self.selected_task.is_none() && !self.tasks.is_empty() {
                    self.selected_task = Some(0);
                }
                // Also refresh detail if viewing one
                if let (View::TaskDetail, Some(detail)) = (&self.view, &self.selected_detail) {
                    if let Ok(updated) = self.client.get_task(&detail.id).await {
                        self.selected_detail = Some(updated);
                    }
                }
                self.status_message = None;
            }
            Err(e) => {
                self.status_message = Some(format!("Error: {}", e));
            }
        }
    }

    pub fn scroll_down(&mut self) {
        match self.view {
            View::TaskList => {
                if !self.tasks.is_empty() {
                    self.selected_task = Some(
                        self.selected_task
                            .map(|i| (i + 1).min(self.tasks.len() - 1))
                            .unwrap_or(0),
                    );
                }
            }
            View::TaskDetail => match self.detail_pane {
                DetailPane::Info => {
                    self.info_scroll = self.info_scroll.saturating_add(1);
                }
                DetailPane::Plan => {
                    self.plan_scroll = self.plan_scroll.saturating_add(1);
                }
                DetailPane::Subtasks => {
                    if let Some(detail) = &self.selected_detail {
                        if !detail.subtasks.is_empty() {
                            self.selected_subtask = Some(
                                self.selected_subtask
                                    .map(|i| (i + 1).min(detail.subtasks.len() - 1))
                                    .unwrap_or(0),
                            );
                        }
                    }
                }
                DetailPane::Result => {
                    self.result_scroll = self.result_scroll.saturating_add(1);
                }
            },
            View::SubtaskDetail => {
                self.subtask_scroll = self.subtask_scroll.saturating_add(1);
            }
        }
    }

    pub fn scroll_up(&mut self) {
        match self.view {
            View::TaskList => {
                self.selected_task = Some(
                    self.selected_task
                        .map(|i| i.saturating_sub(1))
                        .unwrap_or(0),
                );
            }
            View::TaskDetail => match self.detail_pane {
                DetailPane::Info => {
                    self.info_scroll = self.info_scroll.saturating_sub(1);
                }
                DetailPane::Plan => {
                    self.plan_scroll = self.plan_scroll.saturating_sub(1);
                }
                DetailPane::Subtasks => {
                    self.selected_subtask = Some(
                        self.selected_subtask
                            .map(|i| i.saturating_sub(1))
                            .unwrap_or(0),
                    );
                }
                DetailPane::Result => {
                    self.result_scroll = self.result_scroll.saturating_sub(1);
                }
            },
            View::SubtaskDetail => {
                self.subtask_scroll = self.subtask_scroll.saturating_sub(1);
            }
        }
    }

    pub fn scroll_to_top(&mut self) {
        match self.view {
            View::TaskList => {
                self.selected_task = Some(0);
            }
            View::TaskDetail => match self.detail_pane {
                DetailPane::Info => {
                    self.info_scroll = 0;
                }
                DetailPane::Plan => {
                    self.plan_scroll = 0;
                }
                DetailPane::Subtasks => {
                    self.selected_subtask = Some(0);
                }
                DetailPane::Result => {
                    self.result_scroll = 0;
                }
            },
            View::SubtaskDetail => {
                self.subtask_scroll = 0;
            }
        }
    }

    pub fn next_pane(&mut self) {
        if self.view == View::TaskDetail {
            self.detail_pane = match self.detail_pane {
                DetailPane::Info => DetailPane::Plan,
                DetailPane::Plan => DetailPane::Subtasks,
                DetailPane::Subtasks => {
                    if self.selected_detail.as_ref().map(|d| d.result.is_some() || d.error.is_some()).unwrap_or(false) {
                        DetailPane::Result
                    } else {
                        DetailPane::Info
                    }
                }
                DetailPane::Result => DetailPane::Info,
            };
        }
    }

    pub fn prev_pane(&mut self) {
        if self.view == View::TaskDetail {
            self.detail_pane = match self.detail_pane {
                DetailPane::Info => {
                    if self.selected_detail.as_ref().map(|d| d.result.is_some() || d.error.is_some()).unwrap_or(false) {
                        DetailPane::Result
                    } else {
                        DetailPane::Subtasks
                    }
                }
                DetailPane::Plan => DetailPane::Info,
                DetailPane::Subtasks => DetailPane::Plan,
                DetailPane::Result => DetailPane::Subtasks,
            };
        }
    }

    pub fn select_task(&mut self) {
        match self.view {
            View::TaskList => {
                if let Some(idx) = self.selected_task {
                    if let Some(task) = self.tasks.get(idx) {
                        let task_id = task.id.clone();
                        // We'll fetch the detail in the next refresh cycle
                        // For now, store a placeholder
                        self.selected_detail = Some(TaskDetail {
                            id: task_id,
                            question: task.question.clone(),
                            status: task.status.clone(),
                            phase: task.phase.clone(),
                            plan: task.plan.clone(),
                            result: task.result.clone(),
                            review_notes: None,
                            pending_question: task.pending_question.clone(),
                            error: task.error.clone(),
                            subtasks: Vec::new(),
                        });
                        self.view = View::TaskDetail;
                        self.selected_subtask = None;
                        self.plan_scroll = 0;
                        self.result_scroll = 0;
                        self.detail_pane = DetailPane::default();
                    }
                }
            }
            View::TaskDetail => {
                // If on subtasks pane and a subtask is selected, expand it
                if self.detail_pane == DetailPane::Subtasks && self.selected_subtask.is_some() {
                    self.view = View::SubtaskDetail;
                    self.subtask_scroll = 0;
                }
            }
            View::SubtaskDetail => {}
        }
    }

    pub fn back(&mut self) {
        match self.view {
            View::SubtaskDetail => {
                self.view = View::TaskDetail;
            }
            View::TaskDetail => {
                self.view = View::TaskList;
                self.selected_detail = None;
                self.selected_subtask = None;
                // Clear message draft when leaving task
                self.input.clear();
            }
            View::TaskList => {}
        }
    }

    pub fn get_selected_subtask(&self) -> Option<&crate::api::Subtask> {
        self.selected_detail
            .as_ref()
            .and_then(|d| self.selected_subtask.and_then(|i| d.subtasks.get(i)))
    }

    pub fn start_new_task(&mut self) {
        self.mode = Mode::Input;
        self.input_purpose = Some(InputPurpose::NewTask);
        self.input.clear();
    }

    pub fn start_message(&mut self) {
        if self.view == View::TaskDetail && self.selected_detail.is_some() {
            self.mode = Mode::Input;
            self.input_purpose = Some(InputPurpose::Message);
            // Don't clear input - preserve draft message
        }
    }

    pub fn cancel_input(&mut self) {
        self.mode = Mode::Normal;
        // Only clear input for new task, preserve message drafts
        if self.input_purpose == Some(InputPurpose::NewTask) {
            self.input.clear();
        }
        self.input_purpose = None;
    }

    pub async fn submit_input(&mut self) {
        if self.input.is_empty() {
            self.cancel_input();
            return;
        }

        match self.input_purpose {
            Some(InputPurpose::NewTask) => {
                if let Err(e) = self.client.create_task(&self.input).await {
                    self.status_message = Some(format!("Error: {}", e));
                } else {
                    self.status_message = Some("Task created".to_string());
                }
            }
            Some(InputPurpose::Message) => {
                if let Some(detail) = &self.selected_detail {
                    if let Err(e) = self.client.send_message(&detail.id, &self.input).await {
                        self.status_message = Some(format!("Error: {}", e));
                    } else {
                        self.status_message = Some("Message sent".to_string());
                    }
                }
            }
            None => {}
        }

        self.cancel_input();
        self.refresh().await;
    }

    pub async fn approve_plan(&mut self) {
        if let Some(detail) = &self.selected_detail {
            if detail.pending_question.is_some() {
                if let Err(e) = self.client.send_message(&detail.id, "approve").await {
                    self.status_message = Some(format!("Error: {}", e));
                } else {
                    self.status_message = Some("Plan approved".to_string());
                }
                self.refresh().await;
            }
        }
    }

    pub async fn delete_task(&mut self) {
        match self.view {
            View::TaskList => {
                // Delete selected task from list
                if let Some(idx) = self.selected_task {
                    if let Some(task) = self.tasks.get(idx) {
                        let task_id = task.id.clone();
                        if let Err(e) = self.client.delete_task(&task_id).await {
                            self.status_message = Some(format!("Error: {}", e));
                        } else {
                            self.status_message = Some("Task deleted".to_string());
                        }
                        self.refresh().await;
                    }
                }
            }
            View::TaskDetail => {
                // Delete current task and go back to list
                if let Some(detail) = &self.selected_detail {
                    let task_id = detail.id.clone();
                    if let Err(e) = self.client.delete_task(&task_id).await {
                        self.status_message = Some(format!("Error: {}", e));
                    } else {
                        self.status_message = Some("Task deleted".to_string());
                        self.back();
                    }
                    self.refresh().await;
                }
            }
            View::SubtaskDetail => {}
        }
    }
}
