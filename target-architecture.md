# C-Spec target architecture

- My computer hosts the local Kubernetes cluster.
- Kubernetes runs the C-Spec coordinator and dashboard.
- Kaggle Notebook sessions provide temporary model inference capacity.
- Kaggle workers request jobs from the coordinator; the coordinator does
  not depend on fixed Kaggle worker URLs.
- The coordinator and its API must stay private until worker authentication
  and a secure HTTPS connection are implemented.
- This setup is for experiments. It does not provide business-grade
  availability if my computer or a Kaggle session stops.