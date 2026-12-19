
import argparse
from ultimate_ai.agents.registry import list_agents
from ultimate_ai.agent_runtime import run_demo
from ultimate_ai.improvement import create_report
from ultimate_ai.scheduler import run_forever

def main():
    parser = argparse.ArgumentParser(prog="utai")
    parser.add_argument("command", choices=["agents", "demo", "improve", "daemon"])
    args = parser.parse_args()
    if args.command == "agents":
        for a in list_agents():
            print(f"[{a.department}] {a.name}: {a.purpose}")
    elif args.command == "demo":
        print(run_demo())
    elif args.command == "improve":
        print(f"Report created: {create_report()}")
    elif args.command == "daemon":
        run_forever()
if __name__ == "__main__":
    main()
