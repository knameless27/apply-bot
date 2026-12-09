"""LinkedIn job application worker for Job Hunter AI.

This worker can run independently of the Local AI Orchestrator.
It handles LinkedIn login, job search, and application flow.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.common.exceptions import NoSuchElementException
import pyautogui
import keyboard


@dataclass
class ApplicationEnv:
    name: str
    lastname: str
    email: str
    password: str
    position: str
    site: str = "Linkedin"
    replaced_text: str = ""


@dataclass
class ApplicationResult:
    success: bool
    applications_count: int = 0
    error: Optional[str] = None


class LinkedInWorker:
    """Worker that automates LinkedIn job applications using Selenium."""

    def __init__(self) -> None:
        self.driver: Optional[webdriver.Chrome] = None

    def run(self, env: ApplicationEnv) -> ApplicationResult:
        """Execute the full LinkedIn application flow."""
        try:
            self.driver = webdriver.Chrome()
            self.driver.maximize_window()

            self._login(env)
            self._search_jobs(env)
            self._apply_to_offers(env)

            return ApplicationResult(success=True, applications_count=1)
        except Exception as exc:  # noqa: BLE001
            return ApplicationResult(success=False, error=str(exc))
        finally:
            if self.driver:
                try:
                    self.driver.quit()
                except Exception:
                    pass

    def _login(self, env: ApplicationEnv) -> None:
        assert self.driver is not None
        driver = self.driver

        driver.get("https://www.linkedin.com/")
        time.sleep(3)

        email_input = driver.find_element(By.NAME, "session_key")
        pwd_input = driver.find_element(By.NAME, "session_password")
        submit_btn = driver.find_element(By.CLASS_NAME, "sign-in-form__submit-btn--full-width")

        email_input.send_keys(env.email)
        pwd_input.send_keys(env.password)
        time.sleep(2)
        submit_btn.click()
        time.sleep(2)

        try:
            driver.find_element(By.CLASS_NAME, "nav__button__muted--signin")
            pyautogui.alert("Check all the verify section and then click Ok!")
        except NoSuchElementException:
            print("Verify page not found! :D")

    def _search_jobs(self, env: ApplicationEnv) -> None:
        assert self.driver is not None
        driver = self.driver

        driver.get("https://www.linkedin.com/jobs")
        time.sleep(3)

        app_input = driver.find_element(By.CLASS_NAME, "jobs-search-box__keyboard-text-input")
        app_input.send_keys(env.position)
        time.sleep(2)
        keyboard.press("enter")
        time.sleep(5)

        pyautogui.moveTo(593, 352, 1)
        pyautogui.click()

    def _apply_to_offers(self, env: ApplicationEnv) -> None:
        assert self.driver is not None
        driver = self.driver

        from apply import Apply
        apply_bot = Apply()
        apply_bot.start(driver)
        pyautogui.alert("it's over!")
