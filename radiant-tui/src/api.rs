use anyhow::Result;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Task {
    pub id: String,
    pub question: String,
    pub status: String,
    pub phase: Option<String>,
    pub plan: Option<String>,
    pub result: Option<String>,
    pub pending_question: Option<String>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Subtask {
    pub id: String,
    pub question: String,
    pub status: String,
    pub result: Option<String>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskDetail {
    pub id: String,
    pub question: String,
    pub status: String,
    pub phase: Option<String>,
    pub plan: Option<String>,
    pub result: Option<String>,
    pub review_notes: Option<String>,
    pub pending_question: Option<String>,
    pub error: Option<String>,
    pub subtasks: Vec<Subtask>,
}

pub struct ApiClient {
    client: reqwest::Client,
    base_url: String,
}

impl ApiClient {
    pub fn new(base_url: String) -> Self {
        Self {
            client: reqwest::Client::new(),
            base_url,
        }
    }

    pub async fn list_tasks(&self) -> Result<Vec<Task>> {
        let url = format!("{}/tasks", self.base_url);
        let resp = self.client.get(&url).send().await?;
        let tasks = resp.json().await?;
        Ok(tasks)
    }

    pub async fn get_task(&self, task_id: &str) -> Result<TaskDetail> {
        let url = format!("{}/tasks/{}", self.base_url, task_id);
        let resp = self.client.get(&url).send().await?;
        let task = resp.json().await?;
        Ok(task)
    }

    pub async fn create_task(&self, question: &str) -> Result<()> {
        let url = format!("{}/tasks", self.base_url);
        self.client
            .post(&url)
            .json(&serde_json::json!({ "question": question }))
            .send()
            .await?;
        Ok(())
    }

    pub async fn send_message(&self, task_id: &str, content: &str) -> Result<()> {
        let url = format!("{}/tasks/{}/messages", self.base_url, task_id);
        self.client
            .post(&url)
            .json(&serde_json::json!({ "content": content }))
            .send()
            .await?;
        Ok(())
    }

    pub async fn delete_task(&self, task_id: &str) -> Result<()> {
        let url = format!("{}/tasks/{}", self.base_url, task_id);
        self.client.delete(&url).send().await?;
        Ok(())
    }
}
