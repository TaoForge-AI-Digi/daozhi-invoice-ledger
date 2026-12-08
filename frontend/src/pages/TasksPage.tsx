import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Empty,
  Form,
  Input,
  Modal,
  Progress,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
  message,
} from 'antd';
import {
  CheckCircleOutlined,
  CloudUploadOutlined,
  FileExcelOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  StopOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import type { UploadFile } from 'antd/es/upload/interface';
import dayjs from 'dayjs';
import {
  approveTask,
  createTask,
  exportTask,
  getTask,
  listTasks,
  rejectTask,
  runTask,
} from '../services/api';
import type { DeliveryContract, Task, TaskDetail, TaskStatus } from '../types/invoice';
import styles from './TasksPage.module.css';

const STATUS_COLORS: Record<string, string> = {
  草稿: 'default',
  解析中: 'processing',
  待审核: 'warning',
  已通过: 'success',
  已驳回: 'error',
  解析失败: 'error',
};

const formatCurrency = (val: number | string | null | undefined): string => {
  if (val == null || val === '') return '-';
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return '¥' + num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};

export default function TasksPage() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [fileList, setFileList] = useState<UploadFile[]>([]);
  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);
  const [form] = Form.useForm();
  const pollRef = useRef<number | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const data = await listTasks({ page: 1, page_size: 50 });
      setTasks(data.items);
    } catch (error) {
      if (!silent) message.error('加载任务失败');
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Auto-refresh while any task is running so progress is visible.
  useEffect(() => {
    const hasRunning = tasks.some((t) => t.status === '解析中');
    if (hasRunning && pollRef.current == null) {
      pollRef.current = window.setInterval(() => void load(true), 2500);
    }
    if (!hasRunning && pollRef.current != null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
    return () => {
      if (pollRef.current != null) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [tasks, load]);

  const openDetail = async (id: number) => {
    setDetailLoading(true);
    setDetailOpen(true);
    try {
      const data = await getTask(id);
      setDetail(data);
    } catch {
      message.error('加载任务详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleCreate = async () => {
    try {
      const values = await form.validateFields();
      const contract: DeliveryContract = {
        require_fields: [
          'invoice_number',
          'issue_date',
          'buyer_name',
          'seller_name',
          'item_name',
          'total_with_tax',
        ],
        require_balanced: values.require_balanced,
        max_pending: 0,
        min_jev_score: Number(values.min_jev_score) || 0,
      };
      setSubmitting(true);
      const files = fileList
        .map((f) => f.originFileObj as File | undefined)
        .filter((f): f is File => Boolean(f));
      const created = await createTask({
        goal: values.goal,
        files,
        created_by: values.created_by,
        deliverable_contract: contract,
      });
      message.success(`任务 #${created.id} 已创建，共 ${created.total_invoices} 张票据`);
      setCreateOpen(false);
      form.resetFields();
      setFileList([]);
      await load();
    } catch (error: unknown) {
      const err = error as { response?: { data?: { detail?: string } } };
      if (err?.response?.data?.detail) message.error(err.response.data.detail);
    } finally {
      setSubmitting(false);
    }
  };

  const handleRun = async (id: number) => {
    try {
      const res = await runTask(id);
      message.success(`已开始处理 ${res.invoice_count} 张票据`);
      await load(true);
    } catch (error: unknown) {
      const err = error as { response?: { data?: { detail?: string } } };
      message.error(err?.response?.data?.detail || '启动失败');
    }
  };

  const handleApprove = async (id: number) => {
    try {
      await approveTask(id, '管理员');
      message.success('已通过审核');
      await load(true);
    } catch (error: unknown) {
      const err = error as { response?: { data?: { detail?: string } } };
      message.error(err?.response?.data?.detail || '审核失败');
    }
  };

  const handleReject = (id: number) => {
    let reason = '';
    Modal.confirm({
      title: `驳回任务 #${id}`,
      content: (
        <Input.TextArea
          rows={3}
          placeholder="请填写驳回理由（必填）"
          onChange={(e) => {
            reason = e.target.value;
          }}
        />
      ),
      okText: '确认驳回',
      okButtonProps: { danger: true },
      onOk: async () => {
        if (!reason.trim()) {
          message.warning('请填写驳回理由');
          return Promise.reject();
        }
        try {
          await rejectTask(id, reason.trim());
          message.success('已驳回');
          await load(true);
        } catch (error: unknown) {
          const err = error as { response?: { data?: { detail?: string } } };
          message.error(err?.response?.data?.detail || '驳回失败');
          return Promise.reject();
        }
        return undefined;
      },
    });
  };

  const handleExport = async (id: number) => {
    try {
      const name = await exportTask(id);
      message.success(`已导出 ${name}`);
    } catch {
      message.error('导出失败');
    }
  };

  const columns: ColumnsType<Task> = [
    {
      title: '任务',
      dataIndex: 'goal',
      key: 'goal',
      render: (_: unknown, record) => (
        <div className={styles.goalCell}>
          <span className={styles.taskId}>#{record.id}</span>
          <span className={styles.goalText} title={record.goal}>
            {record.goal}
          </span>
        </div>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (status: TaskStatus) => <Tag color={STATUS_COLORS[status] || 'default'}>{status}</Tag>,
    },
    {
      title: '识别进度',
      key: 'progress',
      width: 150,
      render: (_: unknown, record) => {
        const pct = record.total_invoices
          ? Math.round((record.processed_count / record.total_invoices) * 100)
          : 0;
        return (
          <div>
            <Progress percent={pct} size="small" showInfo={false} />
            <span className={styles.progressText}>
              {record.processed_count}/{record.total_invoices} · 达标 {record.ready_count} · 待确认{' '}
              {record.pending_count}
            </span>
          </div>
        );
      },
    },
    {
      title: '价税合计',
      dataIndex: 'total_with_tax',
      key: 'total_with_tax',
      width: 130,
      align: 'right',
      render: (val: number | string) => <span className="tabular">{formatCurrency(val)}</span>,
    },
    {
      title: 'Agent 完成',
      dataIndex: 'agent_complete',
      key: 'agent_complete',
      width: 100,
      align: 'center',
      render: (done: boolean) =>
        done ? <Tag color="success">已达成</Tag> : <Tag color="default">未达成</Tag>,
    },
    {
      title: '审核',
      dataIndex: 'approved',
      key: 'approved',
      width: 90,
      align: 'center',
      render: (approved: boolean, record) =>
        approved ? (
          <Tag color="success">通过</Tag>
        ) : record.status === '已驳回' ? (
          <Tag color="error">驳回</Tag>
        ) : (
          <Tag>待审</Tag>
        ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 150,
      render: (val: string) => dayjs(val).format('MM-DD HH:mm'),
    },
    {
      title: '操作',
      key: 'actions',
      width: 260,
      render: (_: unknown, record) => (
        <Space size={4} wrap>
          <Button
            size="small"
            icon={<PlayCircleOutlined />}
            onClick={() => handleRun(record.id)}
            disabled={record.total_invoices === 0 || record.status === '解析中'}
          >
            执行
          </Button>
          <Tooltip title={record.agent_complete ? '' : '需 Agent 先达成交付契约'}>
            <Button
              size="small"
              type="primary"
              icon={<CheckCircleOutlined />}
              onClick={() => handleApprove(record.id)}
              disabled={!record.agent_complete || record.approved}
            >
              通过
            </Button>
          </Tooltip>
          <Button
            size="small"
            danger
            icon={<StopOutlined />}
            onClick={() => handleReject(record.id)}
            disabled={record.approved}
          >
            驳回
          </Button>
          <Button size="small" icon={<FileExcelOutlined />} onClick={() => handleExport(record.id)}>
            导出
          </Button>
          <Button size="small" type="link" onClick={() => void openDetail(record.id)}>
            详情
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <div>
          <Typography.Title level={3} className={styles.title}>
            报销任务
          </Typography.Title>
          <Typography.Text type="secondary">
            一个任务 = 用户目标 + 一批票据 + 交付契约。Agent 跑完并达成契约后，才进入人工审核。
          </Typography.Text>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => void load()}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            新建任务
          </Button>
        </Space>
      </div>

      <Card className={styles.tableCard}>
        <Table
          rowKey="id"
          loading={loading}
          columns={columns}
          dataSource={tasks}
          pagination={false}
          locale={{ emptyText: <Empty description="还没有任务，先新建一个报销批次" /> }}
          scroll={{ x: 1080 }}
        />
      </Card>

      <Modal
        title="新建报销任务"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={handleCreate}
        confirmLoading={submitting}
        okText="创建任务"
        width={620}
      >
        <Form form={form} layout="vertical" initialValues={{ require_balanced: true, min_jev_score: 0 }}>
          <Form.Item
            name="goal"
            label="报销目标"
            rules={[{ required: true, message: '请描述这次报销的目标' }]}
          >
            <Input.TextArea
              rows={3}
              placeholder="例如：报销 11 月差旅与云服务费用，按科目汇总成台账"
            />
          </Form.Item>
          <Form.Item name="created_by" label="发起人">
            <Input placeholder="可选" />
          </Form.Item>
          <Form.Item label="票据文件">
            <Upload
              multiple
              beforeUpload={() => false}
              fileList={fileList}
              onChange={({ fileList: next }) => setFileList(next)}
              accept=".pdf,.jpg,.jpeg,.png"
            >
              <Button icon={<CloudUploadOutlined />}>选择票据（PDF / 图片）</Button>
            </Upload>
          </Form.Item>
          <Space size={24}>
            <Form.Item name="require_balanced" label="要求金额对平" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="min_jev_score" label="Jev 判卷下限（0=不强制）">
              <Input type="number" min={0} max={1} step={0.05} style={{ width: 140 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>

      <Modal
        title={detail ? `任务 #${detail.id} 详情` : '任务详情'}
        open={detailOpen}
        onCancel={() => setDetailOpen(false)}
        footer={null}
        width={860}
      >
        {detailLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}>
            <Spin />
          </div>
        ) : null}
        {detail && (
          <div>
            <Descriptions column={2} size="small" bordered>
              <Descriptions.Item label="目标" span={2}>
                {detail.goal}
              </Descriptions.Item>
              <Descriptions.Item label="状态">{detail.status}</Descriptions.Item>
              <Descriptions.Item label="Agent 完成">
                {detail.agent_complete ? '是' : '否'}
              </Descriptions.Item>
              <Descriptions.Item label="管理员通过">
                {detail.approved ? `是（${detail.approved_by || '-'}）` : '否'}
              </Descriptions.Item>
              <Descriptions.Item label="价税合计">
                {formatCurrency(detail.total_with_tax)}
              </Descriptions.Item>
              <Descriptions.Item label="契约达标">
                {detail.ready_count}/{detail.total_invoices}
              </Descriptions.Item>
              <Descriptions.Item label="待确认">{detail.pending_count}</Descriptions.Item>
            </Descriptions>

            {detail.verification?.violations && detail.verification.violations.length > 0 && (
              <Alert
                className={styles.violationAlert}
                type="warning"
                showIcon
                message="未满足交付契约的单据"
                description={
                  <ul className={styles.violationList}>
                    {detail.verification.violations.map((v) => (
                      <li key={v.invoice_id}>
                        <strong>{v.file_name}</strong>：{v.violations.join('；')}
                      </li>
                    ))}
                  </ul>
                }
              />
            )}

            {detail.reject_reason && (
              <Alert
                className={styles.violationAlert}
                type="error"
                showIcon
                message="驳回理由"
                description={detail.reject_reason}
              />
            )}

            <Table
              className={styles.detailTable}
              rowKey="id"
              size="small"
              pagination={false}
              dataSource={detail.invoices}
              columns={[
                { title: 'ID', dataIndex: 'id', width: 60 },
                { title: '文件', dataIndex: 'file_name', ellipsis: true },
                { title: '票号', dataIndex: 'invoice_number', width: 150 },
                { title: '状态', dataIndex: 'status', width: 90 },
                {
                  title: '价税合计',
                  dataIndex: 'total_with_tax',
                  width: 120,
                  align: 'right',
                  render: (v: number | string) => formatCurrency(v),
                },
                { title: 'Jev', dataIndex: 'jev_score', width: 80, align: 'right' },
                { title: '识别引擎', dataIndex: 'ocr_engine', width: 150, ellipsis: true },
              ]}
            />
          </div>
        )}
      </Modal>
    </div>
  );
}
