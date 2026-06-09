# Kubernetes (K8s) Deployment & Live Cloud Infrastructure Guide

This guide breaks down exactly how the provided Kubernetes manifests function and outlines the strategic paths required to deploy this platform onto a live cloud infrastructure (e.g., AWS, GCP, Azure).

---

## Part 1: How the Current `k8s/` Folder Works

The `k8s/` directory encapsulates the platform into containerized, orchestratable components. It follows a traditional microservice topology:

### 1. Networking & Isolation (`namespace.yaml`)
Creates the `document-insight` virtual cluster. All subsequent resources are strictly bound to this namespace to avoid polluting the global cluster state.

### 2. Configuration & Secrets (`config-secrets.yaml`)
Extracts all hardcoded passwords, API keys, and environment variables from the codebase into K8s-native `ConfigMap` and `Secret` objects. This allows you to rotate credentials (like the `MINIO_ROOT_PASSWORD`) without needing to rebuild your Docker images.

### 3. State & Storage (`persistence.yaml`)
Defines `PersistentVolumeClaims` (PVCs). Containers are ephemeral—they lose all data when they crash. These PVCs dynamically request raw disk space from the underlying Kubernetes node to ensure databases survive pod restarts.

### 4. Stateful Backends (`postgres.yaml`, `infra.yaml`)
*   **Postgres (`postgres.yaml`)**: Deployed as a `StatefulSet` rather than a standard `Deployment` to ensure stable network IDs and strict ordering, which is vital for database integrity.
*   **MinIO & RabbitMQ (`infra.yaml`)**: Deployed to handle object storage and message queueing. They attach to the PVCs defined earlier. Internal K8s `Services` (e.g., `minio-svc`, `rabbitmq-svc`) act as stable DNS names so the web layer can always locate them.

### 5. Application Layer (`apps.yaml`)
Deploys the stateless custom-written Python code.
*   **`gateway` Deployment**: Scaled to 2 replicas for high availability. Exposed via a `LoadBalancer` service to intercept external web traffic.
*   **`worker` Deployment**: Scaled to 2 replicas. Doesn't have an external service attached because it only polls RabbitMQ securely from the inside.
*   **`minio-setup` Job**: A one-time execution script that pings the MinIO server until it boots, and then automatically creates the `documents` bucket.

---

## Part 2: Implementing in Live Cloud Infrastructure

While the current `k8s/` manifests work perfectly for a local test cluster (like Minikube, kind, or K3s), taking this into production on a cloud provider (AWS EKS, GCP GKE, Azure AKS) requires architectural shifts.

### > [!WARNING]
> Do **NOT** push the `config-secrets.yaml` to a public repository if it contains real passwords.

### Step 1: Replace Stateful Infrastructure with Managed Services

Running databases (PostgreSQL/RabbitMQ) inside Kubernetes is notoriously difficult to maintain (backups, tuning, disaster recovery). In the cloud, you should delete `postgres.yaml` and `infra.yaml` and replace them with managed equivalents:

*   **Database:** Use **AWS RDS for PostgreSQL** or **GCP Cloud SQL**. Ensure you enable the `pgvector` extension.
*   **Object Storage:** Replace MinIO with **Amazon S3** or **Google Cloud Storage (GCS)**. They offer 99.999999999% durability out of the box.
*   **Message Queue:** Replace the managed RabbitMQ with **Amazon MQ** or **Google Cloud Pub/Sub**.

*Change required:* Once spun up in the cloud console, you simply update your `platform-secrets` to point K8s to the managed AWS/GCP endpoints rather than internal cluster services!

### Step 2: Implement an Ingress Controller

Currently, `apps.yaml` exposes the Gateway using a `LoadBalancer` service type. This provisions a raw, expensive Layer 4 Cloud Load Balancer per service.

Instead, route all traffic through a unified **Ingress Controller** (like NGINX Ingress, AWS ALB Ingress, or Traefik):
1.  Change the `gateway` Service type from `LoadBalancer` to `ClusterIP`.
2.  Deploy an `Ingress` manifest that natively handles SSL/TLS termination (via Let's Encrypt / cert-manager) and maps domain routes (e.g., `api.yourcompany.com`) securely.

### Step 3: Integrate Enterprise Pipeline Architecture (BFFs)

Recently, we introduced `mobile_bff` and `web_bff` for Enterprise Adoption. The current `k8s/apps.yaml` only reflects the old monolithic gateway.
*   **Action:** Add new Deployments and ClusterIP Services in `apps.yaml` for your `mobile-bff` and `web-bff` Docker images.
*   **Action:** Point your Cloud Ingress routes so `/api/mobile` routes to the mobile BFF and `/api/web` routes to the web BFF.

### Step 4: Secure Secret Management

Do not apply `config-secrets.yaml` manually in production. Use an external vault.
*   Install the **External Secrets Operator** in your cluster. It automatically pulls secure passwords directly from **AWS Secrets Manager** or **HashiCorp Vault** and injects them safely into the pods.

### Step 5: High Availability & Scaling Features

1.  **Horizontal Pod Autoscaler (HPA):** Add HPA manifests to auto-scale the `worker` pods based on CPU usage or RabbitMQ queue depth. When thousands of PDFs are uploaded, K8s will automatically boot up to 20 workers, and scale them down to 1 when done.
2.  **Node Pools:** Create a separate Node Pool with powerful CPUs (or GPUs, if using local LLMs) and apply `nodeSelectors` to your `worker` deployment, ensuring text extraction runs on high-compute instances while the `gateway` runs on cheap, low-memory instances.

## Execution Command

Once you have pointed your `kubectl` context to your live Cloud Cluster (e.g., via `aws eks update-kubeconfig`), applying the stack is as simple as running:

```bash
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/  # Applies all configurations, PVCs, and Deployments
```
