"""Send a scheduled operator notification even when collector dependencies fail."""
import os

import emailer


def main() -> None:
    run_id = os.environ["GITHUB_RUN_ID"]
    url = f'{os.environ["GITHUB_SERVER_URL"]}/{os.environ["GITHUB_REPOSITORY"]}/actions/runs/{run_id}'
    accepted = emailer.send_workflow_failure_alert(
        run_id=run_id,
        run_url=url,
        workflow=os.environ["GITHUB_WORKFLOW"],
        branch=os.environ["GITHUB_REF_NAME"],
        stages=os.environ["STAGES"],
    )
    if accepted is not True:
        raise SystemExit("The operator email was not confirmed. Check the email configuration.")


if __name__ == "__main__":
    main()
