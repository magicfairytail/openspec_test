"""学校教务处端模块（Track 2 教务处全栈线独占）。"""

from fastapi import APIRouter

router = APIRouter(prefix="/academic-affairs", tags=["academic-affairs"])
