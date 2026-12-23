"""Made-up buckets and tasks for trying the board. Nothing here is real work."""
from store import Store

BUCKETS = (
    ("demo-garden", "goal", "Open the community garden", {"status": "in_progress", "due": "2027-04-30", "tasksIn": "jira"}),
    ("demo-baking", "goal", "Learn to bake bread", {}),
    ("demo-shed", "project", "Tidy the tool shed", {"status": "in_progress"}),
)

# column category, bucket, title, other fields
TASKS = (
    ("next", "demo-garden", "Order seeds",
     {"source": "jira", "jiraKey": "DEMO-12", "storyKey": "DEMO-10", "storyTitle": "Planting plan",
      "epicKey": "DEMO-1", "epicTitle": "Garden opening", "due": "2027-01-19"}),
    ("next", "demo-baking", "Find a <b>simple</b> sourdough recipe 🍞", {}),
    ("next", "demo-shed", "Label the shelf marked " + "long" * 20, {}),
    ("doing", "demo-garden", "Draw the plot map",
     {"source": "jira", "jiraKey": "DEMO-14", "epicKey": "DEMO-1", "epicTitle": "Garden opening"}),
    ("doing", "demo-shed", "Sort the hand tools", {}),
    ("waiting", "demo-garden", "Get the water permit",
     {"waitingOn": "the city office", "due": "2027-01-29"}),
    ("waiting", "demo-baking", "Borrow a proofing basket", {"waitingOn": "a neighbor"}),
    ("done", "demo-baking", "Buy flour", {}),
    ("done", "demo-shed", "Clear the floor", {}),
    ("done", "demo-garden", "Share the seed list",
     {"source": "inbox", "notes": "Asked of the whole garden group.", "origin": {
         "kind": "email", "id": "demo-1", "thread": "demo-1", "name": "A Teammate", "day": "2027-01-15", "url": None}}),
)


def fill(store: Store) -> None:
    board = store.snapshot()
    if board["buckets"]:
        return
    for bucket_id, kind, title, fields in BUCKETS:
        store.add_bucket(bucket_id, kind, title, **fields)
    column_ids = {column["category"]: column["id"] for column in board["columns"]}
    for category, bucket_id, title, fields in TASKS:
        store.add_task(bucket_id, title, column_ids[category], **fields)
