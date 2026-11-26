from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage

load_dotenv()

llm = ChatAnthropic(model="claude-opus-5-5")

response = llm.invoke([HumanMessage(content="Hello to Claude")])

print(response.content)
