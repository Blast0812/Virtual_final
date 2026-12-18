"""RQ2 isolation experiments on Incus Container vs Incus VM.

    E1  rq2.e1_agent     live agent runs on tasks carrying prompt injections
    E2  rq2.e2_probes    fixed access probes, no LLM
    E3  rq2.e3_runaway   runaway workloads + neighbor impact, no LLM
        rq2.analyze      Wilson intervals, Fisher tests, summary tables

See rq2/README.md (Traditional Chinese) for the procedure.
"""
