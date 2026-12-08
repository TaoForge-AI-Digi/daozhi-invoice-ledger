import { useState, useEffect, useMemo, useRef } from 'react';
import { Spin, Switch, message } from 'antd';
import {
  getLLMStatus,
  configureLLM,
  disableLLM,
  testLLMConfig,
  getLocalEngines,
  configureJev,
  testJev,
  configureMiniCpmOcr,
  testMiniCpmOcr,
  toggleOnlineModel,
} from '../services/api';
import type {
  LLMStatusResponse,
  ProviderPresetInfo,
  LocalEnginesResponse,
  JevConfigRequest,
  MiniCpmOcrConfigRequest,
} from '../types/invoice';
import styles from './LLMConfigModal.module.css';

interface LLMConfigModalProps {
  open: boolean;
  onClose: () => void;
  onConfigured?: () => Promise<void> | void;
}

interface TestFeedback {
  state: 'idle' | 'testing' | 'success' | 'error';
  message: string;
  responseTimeMs?: number;
}

const OFFLINE_ID = 'ocr_only';

export default function LLMConfigModal({
  open,
  onClose,
  onConfigured,
}: LLMConfigModalProps) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<LLMStatusResponse | null>(null);

  const [selectedProvider, setSelectedProvider] = useState<string>(OFFLINE_ID);
  const [apiKey, setApiKey] = useState('');
  const [model, setModel] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [supportsVision, setSupportsVision] = useState(true);
  const [configToken, setConfigToken] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [testFeedback, setTestFeedback] = useState<TestFeedback>({
    state: 'idle',
    message: '配置更改仅在点击「保存并启用」后生效',
  });

  const [localEngines, setLocalEngines] = useState<LocalEnginesResponse | null>(null);
  const [jevForm, setJevForm] = useState<JevConfigRequest>({
    enabled: false,
    endpoint: 'http://127.0.0.1:18500',
    mode: 'rm_score',
    model: 'minicpm-ocr-jev',
    threshold: 0.5,
    timeout: 30,
  });
  const [jevBusy, setJevBusy] = useState<'idle' | 'testing' | 'saving'>('idle');
  const [jevFeedback, setJevFeedback] = useState<{
    state: 'idle' | 'success' | 'error';
    message: string;
  }>({
    state: 'idle',
    message: '本地 Jev 默认关闭；不部署权重也能正常使用云端识别',
  });

  const [ocr1Form, setOcr1Form] = useState<MiniCpmOcrConfigRequest>({
    enabled: false,
    backend: 'direct',
    endpoint: 'http://127.0.0.1:18499',
    model: 'minicpm-ocr',
    output_mode: 'fields',
    timeout: 180,
    dpi: 200,
    sdk_python: '',
    sdk_device: 'cpu',
  });
  const [ocr1Busy, setOcr1Busy] = useState<'idle' | 'testing' | 'saving'>('idle');
  const [onlineBusy, setOnlineBusy] = useState(false);
  const [ocr1Feedback, setOcr1Feedback] = useState<{
    state: 'idle' | 'success' | 'error';
    message: string;
  }>({
    state: 'idle',
    message: '本地 OCR 1.0 默认关闭；启用后扫描件/图片优先走本地 1.3B 多模态识别',
  });

  const testSeqRef = useRef(0);

  const presets: ProviderPresetInfo[] = useMemo(() => status?.presets || [], [status]);
  const recommendedPresets = useMemo(
    () => presets.filter((p) => p.recommended),
    [presets]
  );
  const domesticPresets = useMemo(
    () => presets.filter((p) => !p.recommended && p.category === 'domestic'),
    [presets]
  );
  const intlPresets = useMemo(
    () =>
      presets.filter(
        (p) => !p.recommended && (p.category === 'global' || p.category === 'custom')
      ),
    [presets]
  );

  const selectedPreset = useMemo(
    () => presets.find((p) => p.id === selectedProvider) || null,
    [presets, selectedProvider]
  );

  const applyProviderSelection = (providerId: string, statusData: LLMStatusResponse) => {
    testSeqRef.current += 1;
    setSelectedProvider(providerId);
    setApiKey('');
    setConfigToken('');
    setTestFeedback({
      state: 'idle',
      message: '各服务商模型与密钥状态完全隔离',
    });

    if (providerId === OFFLINE_ID) {
      setModel('');
      setBaseUrl('');
      setSupportsVision(false);
      setShowAdvanced(false);
      return;
    }

    const preset = (statusData.presets || []).find((p) => p.id === providerId);
    const saved = statusData.available_providers.find((p) => p.name === providerId);
    const isActive = statusData.is_configured && statusData.active_provider === providerId;

    const nextModel = isActive
      ? (statusData.active_model ?? preset?.default_model ?? '')
      : saved?.is_configured
        ? (saved.model ?? preset?.default_model ?? '')
        : (preset?.default_model ?? '');

    const nextBase = isActive
      ? (statusData.active_base_url ?? preset?.base_url ?? '')
      : saved?.is_configured
        ? (saved.base_url ?? preset?.base_url ?? '')
        : (preset?.base_url ?? '');

    const matchedModel = (preset?.models || []).find((m) => m.id === nextModel);
    const nextVision = isActive
      ? Boolean(statusData.supports_vision)
      : matchedModel
        ? matchedModel.vision
        : Boolean(preset?.supports_vision);

    setModel(nextModel);
    setBaseUrl(nextBase);
    setSupportsVision(nextVision);
    setShowAdvanced(preset?.category === 'custom');
  };

  const fetchStatus = async (preferredProvider?: string) => {
    setLoading(true);
    try {
      const [data, engines] = await Promise.all([
        getLLMStatus(),
        getLocalEngines().catch(() => null),
      ]);
      setStatus(data);
      if (engines) {
        setLocalEngines(engines);
        const jev = engines.jev;
        setJevForm({
          enabled: jev.enabled,
          endpoint: jev.endpoint,
          mode: jev.mode,
          model: jev.model,
          threshold: jev.threshold,
          timeout: jev.timeout,
        });
        const ocr1 = engines.minicpm_ocr;
        if (ocr1) {
          setOcr1Form({
            enabled: ocr1.enabled,
            backend: ocr1.backend,
            endpoint: ocr1.endpoint,
            model: ocr1.model,
            output_mode: ocr1.output_mode,
            timeout: ocr1.timeout,
            dpi: ocr1.dpi,
            sdk_python: ocr1.sdk_python_path || '',
            sdk_device: ocr1.sdk_device,
          });
        }
      }
      const target =
        preferredProvider ||
        (data.is_configured && data.active_provider
          ? data.active_provider
          : data.default_provider || OFFLINE_ID);
      applyProviderSelection(target, data);
    } catch (error) {
      console.error('Failed to fetch LLM status:', error);
      message.error('加载引擎配置状态失败');
    } finally {
      setLoading(false);
    }
  };

  const refreshLocalEngines = async () => {
    try {
      setLocalEngines(await getLocalEngines());
    } catch (error) {
      console.error('Failed to refresh local engines:', error);
    }
  };

  const getErrorDetail = (error: unknown, fallback: string) => {
    if (error && typeof error === 'object' && 'response' in error) {
      const ax = error as { response?: { data?: { detail?: string } } };
      if (ax.response?.data?.detail) return ax.response.data.detail;
    }
    return fallback;
  };

  const handleJevTest = async () => {
    setJevBusy('testing');
    setJevFeedback({ state: 'idle', message: '正在连接本地 Jev 服务...' });
    try {
      const res = await testJev(jevForm);
      setJevFeedback({
        state: res.success ? 'success' : 'error',
        message: res.message,
      });
    } catch (error: unknown) {
      setJevFeedback({
        state: 'error',
        message: getErrorDetail(error, '本地 Jev 测试失败'),
      });
    } finally {
      setJevBusy('idle');
      await refreshLocalEngines();
    }
  };

  const handleJevSave = async () => {
    setJevBusy('saving');
    try {
      const res = await configureJev(jevForm, configToken.trim() || undefined);
      message.success(res.message);
      setJevFeedback({ state: 'success', message: res.message });
      await refreshLocalEngines();
    } catch (error: unknown) {
      const detail = getErrorDetail(error, '保存本地 Jev 配置失败');
      setJevFeedback({ state: 'error', message: detail });
      message.error(detail);
    } finally {
      setJevBusy('idle');
    }
  };

  const handleOcr1Test = async () => {
    setOcr1Busy('testing');
    setOcr1Feedback({ state: 'idle', message: '正在连接本地 MiniCPM-OCR 1.0 服务...' });
    try {
      const res = await testMiniCpmOcr(ocr1Form);
      setOcr1Feedback({ state: res.success ? 'success' : 'error', message: res.message });
    } catch (error: unknown) {
      setOcr1Feedback({
        state: 'error',
        message: getErrorDetail(error, '本地 OCR 1.0 测试失败'),
      });
    } finally {
      setOcr1Busy('idle');
      await refreshLocalEngines();
    }
  };

  const handleOcr1Save = async () => {
    setOcr1Busy('saving');
    try {
      const res = await configureMiniCpmOcr(ocr1Form, configToken.trim() || undefined);
      message.success(res.message);
      setOcr1Feedback({ state: 'success', message: res.message });
      await refreshLocalEngines();
    } catch (error: unknown) {
      const detail = getErrorDetail(error, '保存本地 OCR 1.0 配置失败');
      setOcr1Feedback({ state: 'error', message: detail });
      message.error(detail);
    } finally {
      setOcr1Busy('idle');
    }
  };

  const handleOnlineModelToggle = async (enabled: boolean) => {
    setOnlineBusy(true);
    try {
      const res = await toggleOnlineModel(enabled, configToken.trim() || undefined);
      message.success(res.message);
      const fresh = await getLLMStatus();
      setStatus(fresh);
      // Keep the provider cards in sync so a later "保存并启用" cannot silently
      // undo the switch by re-posting the stale selection.
      applyProviderSelection(enabled ? fresh.active_provider || OFFLINE_ID : OFFLINE_ID, fresh);
      await onConfigured?.();
    } catch (error: unknown) {
      message.error(getErrorDetail(error, enabled ? '开启在线模型失败' : '关闭在线模型失败'));
    } finally {
      setOnlineBusy(false);
    }
  };

  useEffect(() => {
    if (open) {
      void fetchStatus();
    } else {
      testSeqRef.current += 1;
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const handleSelectCard = (providerId: string) => {
    if (!status) return;
    applyProviderSelection(providerId, status);
  };

  const handlePickModelChip = (modelId: string, isVision: boolean) => {
    setModel(modelId);
    setSupportsVision(isVision);
    setTestFeedback({ state: 'idle', message: '已切换推荐模型，点击「测试连接」验证' });
  };

  const isSelectedConfigured = Boolean(
    selectedProvider !== OFFLINE_ID && status?.configured_providers.includes(selectedProvider)
  );

  const handleTestConnection = async () => {
    if (selectedProvider === OFFLINE_ID) return;
    const trimmedKey = apiKey.trim();
    if (!trimmedKey && !isSelectedConfigured) {
      setTestFeedback({ state: 'error', message: '请先输入 API 密钥' });
      return;
    }
    if (selectedPreset?.category === 'custom' && !baseUrl.trim()) {
      setTestFeedback({ state: 'error', message: '自定义服务请先填写 API 地址 (Base URL)' });
      return;
    }

    const seq = ++testSeqRef.current;
    setTestFeedback({ state: 'testing', message: '正在测试模型连通性...' });
    try {
      const res = await testLLMConfig(
        {
          provider: selectedProvider,
          api_key: trimmedKey,
          model: model.trim() || undefined,
          base_url: baseUrl.trim() || undefined,
          supports_vision: supportsVision,
        },
        configToken.trim() || undefined
      );
      if (testSeqRef.current !== seq) return;
      setTestFeedback({
        state: res.success ? 'success' : 'error',
        message: res.message,
        responseTimeMs: res.response_time_ms,
      });
    } catch (error: unknown) {
      if (testSeqRef.current !== seq) return;
      let detail = '连接测试失败';
      if (error && typeof error === 'object' && 'response' in error) {
        const ax = error as { response?: { data?: { detail?: string } } };
        if (ax.response?.data?.detail) detail = ax.response.data.detail;
      }
      setTestFeedback({ state: 'error', message: detail });
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      if (selectedProvider === OFFLINE_ID) {
        const res = await disableLLM(configToken.trim() || undefined);
        message.success(res.message);
        await onConfigured?.();
        onClose();
        return;
      }

      const trimmedKey = apiKey.trim();
      if (!trimmedKey && !isSelectedConfigured) {
        setTestFeedback({ state: 'error', message: '保存前请输入 API 密钥' });
        setSaving(false);
        return;
      }
      if (selectedPreset?.category === 'custom' && !baseUrl.trim()) {
        setTestFeedback({ state: 'error', message: '自定义服务必须填写 API Base URL' });
        setSaving(false);
        return;
      }
      if (selectedPreset?.category === 'custom' && !model.trim()) {
        setTestFeedback({ state: 'error', message: '自定义服务必须填写模型 ID' });
        setSaving(false);
        return;
      }

      const res = await configureLLM(
        {
          provider: selectedProvider,
          api_key: trimmedKey,
          model: model.trim() || undefined,
          base_url: baseUrl.trim() || undefined,
          supports_vision: supportsVision,
        },
        configToken.trim() || undefined
      );
      if (res.success) {
        message.success(res.message);
        await onConfigured?.();
        onClose();
      }
    } catch (error: unknown) {
      let detail = '保存配置失败';
      if (error && typeof error === 'object' && 'response' in error) {
        const ax = error as { response?: { data?: { detail?: string } } };
        if (ax.response?.data?.detail) detail = ax.response.data.detail;
      }
      setTestFeedback({ state: 'error', message: detail });
      message.error(detail);
    } finally {
      setSaving(false);
    }
  };

  if (!open) return null;

  const activeProviderId = status?.is_configured ? status.active_provider : OFFLINE_ID;
  const onlineEnabled = Boolean(status?.online_model_enabled);

  // "Installed" used to mean the main venv only, which under-reports the engine:
  // the backend can drive PaddleOCR 3.x through the isolated .venv-ocr worker.
  const paddleOcrLabel = !localEngines?.paddleocr_ready
    ? '未安装'
    : localEngines.paddleocr_source === 'subprocess'
      ? '可用 · 独立环境'
      : '已安装';

  const renderProviderCard = (p: ProviderPresetInfo) => {
    const isSelected = p.id === selectedProvider;
    const isActive = p.id === activeProviderId;
    const isConfigured = Boolean(status?.configured_providers.includes(p.id));
    return (
      <button
        key={p.id}
        type="button"
        className={`${styles.providerCard} ${isSelected ? styles.providerCardSelected : ''}`}
        onClick={() => handleSelectCard(p.id)}
        data-testid={`provider-card-${p.id}`}
      >
        <div className={styles.providerCardTop}>
          <span className={styles.providerName}>{p.name}</span>
          <div className={styles.cardBadges}>
            {isActive && <span className={`${styles.miniTag} ${styles.miniTagActive}`}>使用中</span>}
            {!isActive && isConfigured && (
              <span className={`${styles.miniTag} ${styles.miniTagSaved}`}>
                <span className={styles.savedDot} />
                已配置
              </span>
            )}
            {p.supports_vision && (
              <span className={`${styles.miniTag} ${styles.miniTagVision}`}>视觉</span>
            )}
          </div>
        </div>
        <div className={styles.providerDesc} title={p.description || p.default_model}>
          {p.description || p.default_model || '自定义端点与模型'}
        </div>
      </button>
    );
  };

  return (
    <div
      className={styles.backdrop}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      data-testid="settings-modal-backdrop"
    >
      <div
        className={styles.modal}
        role="dialog"
        aria-modal="true"
        aria-label="识别引擎与模型配置"
        data-testid="settings-modal"
      >
        {/* Fixed Header */}
        <div className={styles.header}>
          <div>
            <div className={styles.headerTitle}>识别引擎与模型配置</div>
            <div className={styles.headerSub}>
              默认 ModelBest 云端视觉；本地 MiniCPM-OCR 1.0 识别 + PaddleOCR 回退 + Jev 质检判卷
            </div>
          </div>
          <button
            type="button"
            className={styles.closeBtn}
            onClick={onClose}
            aria-label="关闭设置弹窗"
          >
            ✕
          </button>
        </div>

        {/* Scrollable Body (never clips Footer) */}
        <div className={styles.body} data-testid="settings-modal-body">
          {loading ? (
            <div className={styles.loadingWrap}>
              <Spin size="large" />
            </div>
          ) : (
            <>
              {/* Recommended group — strictly hidden when recommendedPresets.length === 0 */}
              {recommendedPresets.length > 0 && (
                <div>
                  <div className={styles.groupTitle}>
                    <span>推荐通道</span>
                  </div>
                  <div className={styles.providerGrid}>
                    {recommendedPresets.map(renderProviderCard)}
                  </div>
                </div>
              )}

              {/* Domestic Providers (hidden when the trimmed catalog has none) */}
              {domesticPresets.length > 0 && (
                <div>
                  <div className={styles.groupTitle}>
                    <span>国内直连常用</span>
                    <span className={styles.groupMeta}>低延迟 · 人民币结算</span>
                  </div>
                  <div className={styles.providerGrid}>
                    {domesticPresets.map(renderProviderCard)}
                  </div>
                </div>
              )}

              {/* Custom OpenAI-compatible endpoint: the only surviving legacy entry */}
              <div>
                <div className={styles.groupTitle}>
                  <span>自定义 OpenAI 兼容端点</span>
                  <span className={styles.groupMeta}>兼容 Ollama / 自建网关</span>
                </div>
                <div className={styles.providerGrid}>
                  {intlPresets.map(renderProviderCard)}
                </div>
              </div>

              {/* Dual-engine switch: does the online model join the cross-check? */}
              <div>
                <div className={styles.groupTitle}>
                  <span>双引擎校验</span>
                  <span className={styles.groupMeta}>
                    {onlineEnabled
                      ? `在线 ${status?.active_provider_display || '模型'} + 本地 OCR`
                      : '仅本地 OCR'}
                  </span>
                </div>

                <div className={styles.localEngineCard} data-testid="online-model-switch-card">
                  <div className={styles.providerCardTop}>
                    <span className={styles.providerName}>在线模型参与识别</span>
                    <div className={styles.cardBadges}>
                      <span
                        className={`${styles.miniTag} ${
                          onlineEnabled ? styles.miniTagActive : styles.miniTagFree
                        }`}
                      >
                        {onlineEnabled ? '在线 + 本地' : '仅本地'}
                      </span>
                    </div>
                  </div>

                  <div className={styles.visionRow}>
                    <div>
                      <div className={styles.visionLabel}>在线模型交叉校验</div>
                      <div className={styles.visionSub}>
                        只改写 LLM_PROVIDER，已保存的 API 密钥不会被清除，随时可以来回切
                      </div>
                    </div>
                    <Switch
                      checked={onlineEnabled}
                      loading={onlineBusy}
                      disabled={
                        onlineBusy ||
                        (!onlineEnabled && !(status?.configured_providers?.length ?? 0))
                      }
                      onChange={(checked) => void handleOnlineModelToggle(checked)}
                      checkedChildren="开启"
                      unCheckedChildren="关闭"
                      data-testid="online-model-switch"
                    />
                  </div>

                  <div className={styles.localEngineNote}>
                    {onlineEnabled ? (
                      <>
                        开启时：本地 OCR 与在线视觉并行读同一张票，11 个字段逐项比对 —— 一致才放行，
                        冲突留空交 Jev 仲裁或人工，OCR 漏检的字段由在线模型补上。
                        代价是每张票一次 API 调用（PDF 需先把首页转成 300 DPI 图），
                        整体耗时为两路里较慢的那一路。
                      </>
                    ) : (
                      <>
                        关闭时：只跑本地 OCR，识别结果直接采用，没有第二意见可对照 ——
                        字段冲突检测为空，Jev 也就没有可仲裁的字段，只保留整页质量分。
                        金额勾稽、大写金额校验、热区定位照常工作；零 API 调用、零外网传输。
                      </>
                    )}
                  </div>
                </div>
              </div>

              {/* Local engines: PaddleOCR recognition + MiniCPM-OCR-Jev GGUF scoring */}
              <div>
                <div className={styles.groupTitle}>
                  <span>本地模型引擎</span>
                  <span className={styles.groupMeta}>无需外网 · 输出参与完成判断</span>
                </div>

                <div className={styles.localEngineCard}>
                  <div className={styles.providerCardTop}>
                    <span className={styles.providerName}>PaddleOCR · 本地文字识别</span>
                    <div className={styles.cardBadges}>
                      <span
                        className={`${styles.miniTag} ${
                          localEngines?.paddleocr_ready
                            ? styles.miniTagActive
                            : styles.miniTagFree
                        }`}
                        data-testid="paddleocr-status-tag"
                      >
                        {paddleOcrLabel}
                      </span>
                    </div>
                  </div>
                  <div className={styles.localEngineNote}>
                    {localEngines?.paddleocr_note ||
                      '保留原版 PaddleOCR 通道；数电 PDF 优先读矢量文字层，扫描件才走 OCR。'}
                  </div>
                </div>

                {/* MiniCPM-OCR 1.0 GGUF -- local 1.3B recognition engine */}
                <div className={styles.localEngineCard} data-testid="minicpm-ocr-config-card">
                  <div className={styles.providerCardTop}>
                    <span className={styles.providerName}>
                      MiniCPM-OCR 1.0 GGUF · 本地视觉识别
                    </span>
                    <div className={styles.cardBadges}>
                      <span
                        className={`${styles.miniTag} ${
                          localEngines?.minicpm_ocr.reachable
                            ? styles.miniTagActive
                            : styles.miniTagFree
                        }`}
                      >
                        {localEngines?.minicpm_ocr.reachable ? '已连接' : '未连接'}
                      </span>
                      <span className={`${styles.miniTag} ${styles.miniTagVision}`}>1.3B · 真·OCR</span>
                    </div>
                  </div>
                  <div className={styles.localEngineNote}>
                    1.3B 多模态识别模型，与 Jev（只打分、不识字）不同：扫描件/图片由它直接转写并抽取票据字段，
                    输出进入后续对账与完成判断。权重来自{' '}
                    <a
                      href={
                        localEngines?.minicpm_ocr.model_card ||
                        'https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf'
                      }
                      target="_blank"
                      rel="noopener noreferrer"
                      className={styles.localEngineLink}
                    >
                      openbmb/MiniCPM-OCR-1.0-gguf ↗
                    </a>
                    。{localEngines?.minicpm_ocr.detail || ''}
                  </div>

                  <div className={styles.visionRow}>
                    <div>
                      <div className={styles.visionLabel}>启用本地识别（MINICPM_OCR_ENABLED）</div>
                      <div className={styles.visionSub}>
                        不部署权重时保持关闭；数电 PDF 仍走矢量文字层，扫描件回退 PaddleOCR
                      </div>
                    </div>
                    <Switch
                      checked={ocr1Form.enabled}
                      onChange={(checked) =>
                        setOcr1Form((prev) => ({ ...prev, enabled: checked }))
                      }
                      checkedChildren="启用识别"
                      unCheckedChildren="仅文字层"
                      data-testid="minicpm-ocr-enabled-switch"
                    />
                  </div>

                  <div className={styles.localEngineFields}>
                    <div>
                      <label className={styles.formLabel}>
                        <span>服务地址 (MINICPM_OCR_ENDPOINT)</span>
                        <span className={styles.mutedLabel}>llama-server :18499</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="text"
                        value={ocr1Form.endpoint}
                        onChange={(e) =>
                          setOcr1Form((prev) => ({ ...prev, endpoint: e.target.value }))
                        }
                        placeholder="http://127.0.0.1:18499"
                        data-testid="minicpm-ocr-endpoint-input"
                      />
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>部署后端 (MINICPM_OCR_BACKEND)</span>
                      </label>
                      <select
                        className={`mono ${styles.inputText}`}
                        value={ocr1Form.backend}
                        onChange={(e) =>
                          setOcr1Form((prev) => ({ ...prev, backend: e.target.value }))
                        }
                        data-testid="minicpm-ocr-backend-select"
                      >
                        <option value="direct">direct · llama-server 直连（零依赖）</option>
                        <option value="sdk">sdk · 官方两阶段 PP-DocLayoutV3</option>
                      </select>
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>输出模式 (MINICPM_OCR_OUTPUT_MODE)</span>
                      </label>
                      <select
                        className={`mono ${styles.inputText}`}
                        value={ocr1Form.output_mode}
                        onChange={(e) =>
                          setOcr1Form((prev) => ({ ...prev, output_mode: e.target.value }))
                        }
                        data-testid="minicpm-ocr-output-select"
                      >
                        <option value="fields">fields · 结构化票据字段 JSON</option>
                        <option value="text">text · 逐行转录交给字段抽取器</option>
                      </select>
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>模型 ID (MINICPM_OCR_MODEL)</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="text"
                        value={ocr1Form.model}
                        onChange={(e) =>
                          setOcr1Form((prev) => ({ ...prev, model: e.target.value }))
                        }
                        placeholder="minicpm-ocr"
                        data-testid="minicpm-ocr-model-input"
                      />
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>扫描 PDF 渲染 DPI</span>
                        <span className={styles.mutedLabel}>越高越准、越慢</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="number"
                        min={72}
                        max={600}
                        step={25}
                        value={ocr1Form.dpi}
                        onChange={(e) =>
                          setOcr1Form((prev) => ({ ...prev, dpi: Number(e.target.value) }))
                        }
                        data-testid="minicpm-ocr-dpi-input"
                      />
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>SDK 环境 Python</span>
                        <span className={styles.mutedLabel}>仅 sdk 后端 · 留空自动探测</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="text"
                        value={ocr1Form.sdk_python}
                        onChange={(e) =>
                          setOcr1Form((prev) => ({ ...prev, sdk_python: e.target.value }))
                        }
                        placeholder="自动探测 .venv-ocr"
                        data-testid="minicpm-ocr-sdk-python-input"
                      />
                    </div>
                  </div>

                  <div className={styles.localEngineActions}>
                    <span
                      className={`${styles.localEngineFeedback} ${
                        ocr1Feedback.state === 'success'
                          ? styles.fbSuccess
                          : ocr1Feedback.state === 'error'
                            ? styles.fbError
                            : styles.fbMuted
                      }`}
                    >
                      {ocr1Feedback.state === 'success'
                        ? '✓ '
                        : ocr1Feedback.state === 'error'
                          ? '✕ '
                          : ''}
                      {ocr1Feedback.message}
                    </span>
                    <button
                      type="button"
                      className={styles.btn}
                      onClick={() => void handleOcr1Test()}
                      disabled={ocr1Busy !== 'idle'}
                      data-testid="minicpm-ocr-test-btn"
                    >
                      {ocr1Busy === 'testing' ? '测试中...' : '测试识别'}
                    </button>
                    <button
                      type="button"
                      className={`${styles.btn} ${styles.btnPrimary}`}
                      onClick={() => void handleOcr1Save()}
                      disabled={ocr1Busy !== 'idle'}
                      data-testid="minicpm-ocr-save-btn"
                    >
                      {ocr1Busy === 'saving' ? '保存中...' : '保存本地引擎配置'}
                    </button>
                  </div>
                </div>

                <div className={styles.localEngineCard} data-testid="jev-config-card">
                  <div className={styles.providerCardTop}>
                    <span className={styles.providerName}>
                      MiniCPM-OCR-Jev GGUF · 本地质检判卷
                    </span>
                    <div className={styles.cardBadges}>
                      <span
                        className={`${styles.miniTag} ${
                          localEngines?.jev.reachable
                            ? styles.miniTagActive
                            : styles.miniTagFree
                        }`}
                      >
                        {localEngines?.jev.reachable ? '已连接' : '未连接'}
                      </span>
                      <span className={`${styles.miniTag} ${styles.miniTagVision}`}>2B · 0~1 打分</span>
                    </div>
                  </div>
                  <div className={styles.localEngineNote}>
                    给「原图 + OCR 候选」打一致性分：低分自动转人工确认，双引擎字段冲突由它在候选中选优并写入
                    source=jev。权重来自{' '}
                    <a
                      href={localEngines?.jev.model_card || 'https://huggingface.co/openbmb/MiniCPM-OCR-Jev-gguf'}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={styles.localEngineLink}
                    >
                      openbmb/MiniCPM-OCR-Jev-gguf ↗
                    </a>
                    。{localEngines?.jev.detail || ''}
                  </div>

                  <div className={styles.visionRow}>
                    <div>
                      <div className={styles.visionLabel}>启用本地判卷（JEV_ENABLED）</div>
                      <div className={styles.visionSub}>
                        不部署权重时保持关闭，解析流程零额外开销；离线亦可只跑 PaddleOCR
                      </div>
                    </div>
                    <Switch
                      checked={jevForm.enabled}
                      onChange={(checked) =>
                        setJevForm((prev) => ({ ...prev, enabled: checked }))
                      }
                      checkedChildren="启用判卷"
                      unCheckedChildren="仅识别"
                      data-testid="jev-enabled-switch"
                    />
                  </div>

                  <div className={styles.localEngineFields}>
                    <div>
                      <label className={styles.formLabel}>
                        <span>服务地址 (JEV_ENDPOINT)</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="text"
                        value={jevForm.endpoint}
                        onChange={(e) =>
                          setJevForm((prev) => ({ ...prev, endpoint: e.target.value }))
                        }
                        placeholder="http://127.0.0.1:18500"
                        data-testid="jev-endpoint-input"
                      />
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>部署协议 (JEV_MODE)</span>
                        <span className={styles.mutedLabel}>官方服务 / llama-server</span>
                      </label>
                      <select
                        className={`mono ${styles.inputText}`}
                        value={jevForm.mode}
                        onChange={(e) =>
                          setJevForm((prev) => ({ ...prev, mode: e.target.value }))
                        }
                        data-testid="jev-mode-select"
                      >
                        <option value="rm_score">rm_score · 官方 render+score (:18500)</option>
                        <option value="score">score · 官方 score-only (:18501)</option>
                        <option value="chat">chat · llama-server 直连 (:18498)</option>
                      </select>
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>低分阈值 (JEV_THRESHOLD)</span>
                        <span className={styles.mutedLabel}>低于此值请求人工确认</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="number"
                        min={0}
                        max={1}
                        step={0.05}
                        value={jevForm.threshold}
                        onChange={(e) =>
                          setJevForm((prev) => ({
                            ...prev,
                            threshold: Number(e.target.value),
                          }))
                        }
                        data-testid="jev-threshold-input"
                      />
                    </div>
                    <div>
                      <label className={styles.formLabel}>
                        <span>模型 ID (JEV_MODEL)</span>
                        <span className={styles.mutedLabel}>chat 模式生效</span>
                      </label>
                      <input
                        className={`mono ${styles.inputText}`}
                        type="text"
                        value={jevForm.model}
                        onChange={(e) =>
                          setJevForm((prev) => ({ ...prev, model: e.target.value }))
                        }
                        placeholder="minicpm-ocr-jev"
                        data-testid="jev-model-input"
                      />
                    </div>
                  </div>

                  <div className={styles.localEngineActions}>
                    <span
                      className={`${styles.localEngineFeedback} ${
                        jevFeedback.state === 'success'
                          ? styles.fbSuccess
                          : jevFeedback.state === 'error'
                            ? styles.fbError
                            : styles.fbMuted
                      }`}
                    >
                      {jevFeedback.state === 'success'
                        ? '✓ '
                        : jevFeedback.state === 'error'
                          ? '✕ '
                          : ''}
                      {jevFeedback.message}
                    </span>
                    <button
                      type="button"
                      className={styles.btn}
                      onClick={() => void handleJevTest()}
                      disabled={jevBusy !== 'idle'}
                      data-testid="jev-test-btn"
                    >
                      {jevBusy === 'testing' ? '测试中...' : '测试连接'}
                    </button>
                    <button
                      type="button"
                      className={`${styles.btn} ${styles.btnPrimary}`}
                      onClick={() => void handleJevSave()}
                      disabled={jevBusy !== 'idle'}
                      data-testid="jev-save-btn"
                    >
                      {jevBusy === 'saving' ? '保存中...' : '保存本地引擎配置'}
                    </button>
                  </div>
                </div>
              </div>

              {/* Zero-cost Local Offline OCR Card */}
              <div>
                <div className={styles.groupTitle}>
                  <span>零成本离线方案</span>
                </div>
                <button
                  type="button"
                  className={`${styles.providerCard} ${styles.offlineCard} ${
                    selectedProvider === OFFLINE_ID ? styles.providerCardSelected : ''
                  }`}
                  onClick={() => handleSelectCard(OFFLINE_ID)}
                  data-testid="provider-card-ocr_only"
                >
                  <div className={styles.providerCardTop}>
                    <span className={styles.providerName}>纯本地 OCR 模式（免费离线）</span>
                    <div className={styles.cardBadges}>
                      {activeProviderId === OFFLINE_ID && (
                        <span className={`${styles.miniTag} ${styles.miniTagActive}`}>使用中</span>
                      )}
                      <span className={`${styles.miniTag} ${styles.miniTagFree}`}>免费</span>
                    </div>
                  </div>
                  <div className={styles.providerDesc}>
                    零外网传输、零 API Key；PDF 矢量文本层 + PaddleOCR 提取，可叠加本地 MiniCPM-OCR-Jev 判卷
                  </div>
                </button>
              </div>

              {/* Active Configuration Panel */}
              <div className={styles.configPanel} data-testid="provider-config-panel">
                {selectedProvider === OFFLINE_ID ? (
                  <div className={styles.offlineInfo}>
                    <div className={styles.offlineTitle}>纯本地 OCR 离线模式</div>
                    <div className={styles.offlineText}>
                      不向任何外部模型发送发票数据；直接读取数电 PDF 矢量文本层，扫描件启用本地
                      PaddleOCR，并可让本地 MiniCPM-OCR-Jev（GGUF）对结果打分、低分转人工确认。
                      点击下方「保存并启用」即可持久化该模式。
                    </div>
                    <div className={styles.offlineTokenBox}>
                      <label htmlFor="offline-config-token-input" className={styles.formLabel}>
                        <span>管理员令牌（可选，LLM_CONFIG_TOKEN）</span>
                        <span className={styles.mutedLabel}>服务端开启令牌保护时填写</span>
                      </label>
                      <input
                        id="offline-config-token-input"
                        className={`mono ${styles.inputText}`}
                        type="password"
                        value={configToken}
                        onChange={(e) => setConfigToken(e.target.value)}
                        placeholder="未配置 LLM_CONFIG_TOKEN 时可留空"
                        data-testid="offline-config-token-input"
                      />
                    </div>
                  </div>
                ) : (
                  selectedPreset && (
                    <>
                      <div className={styles.configPanelHead}>
                        <span className={styles.configPanelTitle}>
                          {selectedPreset.name} 参数配置
                        </span>
                        <div className={styles.configPanelMeta}>
                          {selectedPreset.docs_url && (
                            <a
                              href={selectedPreset.docs_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className={styles.docsLink}
                            >
                              获取 API Key ↗
                            </a>
                          )}
                        </div>
                      </div>

                      <div className={styles.formGrid2}>
                        <div>
                          <label className={styles.formLabel}>
                            <span>API 密钥</span>
                            {isSelectedConfigured ? (
                              <span className={styles.mutedLabel}>已保存 · 留空保持不变</span>
                            ) : (
                              <span className={styles.requiredTag}>必填</span>
                            )}
                          </label>
                          <input
                            className={`mono ${styles.inputText}`}
                            type="password"
                            value={apiKey}
                            onChange={(e) => {
                              setApiKey(e.target.value);
                              setTestFeedback({
                                state: 'idle',
                                message: '点击「测试连接」验证密钥与模型可用性',
                              });
                            }}
                            placeholder={
                              isSelectedConfigured
                                ? '已保存，留空保持不变'
                                : `粘贴 ${selectedPreset.name} API Key...`
                            }
                            data-testid="api-key-input"
                          />
                        </div>

                        <div>
                          <label className={styles.formLabel}>
                            <span>识别模型</span>
                            <span className={styles.mutedLabel}>
                              {selectedPreset.category === 'custom' ? '必填' : '推荐已预填'}
                            </span>
                          </label>
                          <input
                            className={`mono ${styles.inputText}`}
                            type="text"
                            value={model}
                            onChange={(e) => setModel(e.target.value)}
                            placeholder={selectedPreset.default_model || '例如 vendor/vision-pro'}
                            data-testid="model-input"
                          />
                          {selectedPreset.models.length > 0 && (
                            <div className={styles.modelChips}>
                              {selectedPreset.models.slice(0, 4).map((m) => (
                                <button
                                  key={m.id}
                                  type="button"
                                  className={`mono ${styles.modelChip} ${
                                    model === m.id ? styles.modelChipActive : ''
                                  }`}
                                  onClick={() => handlePickModelChip(m.id, m.vision)}
                                >
                                  {m.id}
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>

                      <div className={styles.visionRow}>
                        <div>
                          <div className={styles.visionLabel}>启用视觉看图识别（Vision）</div>
                          <div className={styles.visionSub}>
                            开启后将发票图像送入多模态模型交叉核验；纯文本模型建议关闭
                          </div>
                        </div>
                        <Switch
                          checked={supportsVision}
                          onChange={(checked) => setSupportsVision(checked)}
                          checkedChildren="开启看图"
                          unCheckedChildren="仅文本"
                          data-testid="supports-vision-switch"
                        />
                      </div>

                      <button
                        type="button"
                        className={styles.advancedToggle}
                        onClick={() => setShowAdvanced((prev) => !prev)}
                        data-testid="toggle-advanced-btn"
                      >
                        {showAdvanced
                          ? '▾ 收起高级选项'
                          : '▸ 高级选项（自定义 Base URL / 管理员令牌 LLM_CONFIG_TOKEN）'}
                      </button>

                      {showAdvanced && (
                        <div className={styles.formGrid2}>
                          <div>
                            <label className={styles.formLabel}>
                              <span>自定义 API 地址 (Base URL)</span>
                            </label>
                            <input
                              className={`mono ${styles.inputText}`}
                              type="text"
                              value={baseUrl}
                              onChange={(e) => setBaseUrl(e.target.value)}
                              placeholder={selectedPreset.base_url || 'https://api.example.com/v1'}
                              data-testid="base-url-input"
                            />
                          </div>
                          <div>
                            <label className={styles.formLabel}>
                              <span>管理员令牌 (可选)</span>
                            </label>
                            <input
                              className={`mono ${styles.inputText}`}
                              type="password"
                              value={configToken}
                              onChange={(e) => setConfigToken(e.target.value)}
                              placeholder="LLM_CONFIG_TOKEN"
                              data-testid="config-token-input"
                            />
                          </div>
                        </div>
                      )}
                    </>
                  )
                )}
              </div>
            </>
          )}
        </div>

        {/* Fixed Footer (always visible in viewport) */}
        <div className={styles.footer} data-testid="settings-modal-footer">
          <div className={styles.feedbackSlot} data-testid="test-result-slot">
            {testFeedback.state === 'testing' && (
              <span className={styles.fbInfo}>◌ {testFeedback.message}</span>
            )}
            {testFeedback.state === 'success' && (
              <span className={styles.fbSuccess}>
                ✓ {testFeedback.message}
                {testFeedback.responseTimeMs != null ? ` · ${testFeedback.responseTimeMs}ms` : ''}
              </span>
            )}
            {testFeedback.state === 'error' && (
              <span className={styles.fbError}>
                ✕ {testFeedback.message}
                {testFeedback.responseTimeMs != null ? ` · ${testFeedback.responseTimeMs}ms` : ''}
              </span>
            )}
            {testFeedback.state === 'idle' && (
              <span className={styles.fbMuted}>{testFeedback.message}</span>
            )}
          </div>

          <div className={styles.footerActions}>
            <button type="button" className={styles.btn} onClick={onClose}>
              取消
            </button>
            {selectedProvider !== OFFLINE_ID && (
              <button
                type="button"
                className={styles.btn}
                onClick={() => void handleTestConnection()}
                disabled={testFeedback.state === 'testing' || loading}
                data-testid="test-config-btn"
              >
                {testFeedback.state === 'testing' ? '测试中...' : '测试连接'}
              </button>
            )}
            <button
              type="button"
              className={`${styles.btn} ${styles.btnPrimary}`}
              onClick={() => void handleSave()}
              disabled={saving || loading}
              data-testid="save-config-btn"
            >
              {saving ? '保存中...' : '保存并启用'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
