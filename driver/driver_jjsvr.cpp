#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include "openvr_driver.h"

#include <atomic>
#include <cstring>
#include <mutex>
#include <thread>

#pragma comment(lib, "ws2_32.lib")

#pragma pack(push, 1)
struct VRHandPacket {
    uint8_t tracked;
    float pos[3];
    float quat[4];
    float trigger;
    float grip;
    float joy_x;
    float joy_y;
    uint8_t joy_click;
    uint8_t btn_primary;
    uint8_t btn_secondary;
    uint8_t btn_system;
};

struct VRPacket {
    uint32_t magic;
    float head_pos[3];
    float head_quat[4];
    VRHandPacket left;
    VRHandPacket right;
};
#pragma pack(pop)

static std::mutex g_state_mtx;
static VRPacket g_latest_pkt = {
    0x4A4A5356,
    {0.0f, 1.65f, 0.0f}, {1.0f, 0.0f, 0.0f, 0.0f},
    {1, {-0.2f, 1.35f, -0.35f}, {1,0,0,0}, 0,0,0,0, 0,0,0,0},
    {1, { 0.2f, 1.35f, -0.35f}, {1,0,0,0}, 0,0,0,0, 0,0,0,0}
};

class JJSHmdDriver : public vr::ITrackedDeviceServerDriver, public vr::IVRDisplayComponent {
public:
    vr::EVRInitError Activate(uint32_t unObjectId) override {
        id_ = unObjectId;
        auto props = vr::VRProperties()->TrackedDeviceToPropertyContainer(id_);
        vr::VRProperties()->SetStringProperty(props, vr::Prop_ModelNumber_String, "JJSVR_HMD");
        vr::VRProperties()->SetStringProperty(props, vr::Prop_SerialNumber_String, "JJSVR_HMD_001");
        vr::VRProperties()->SetFloatProperty(props, vr::Prop_UserIpdMeters_Float, 0.063f);
        vr::VRProperties()->SetFloatProperty(props, vr::Prop_DisplayFrequency_Float, 60.0f);
        vr::VRProperties()->SetFloatProperty(props, vr::Prop_SecondsFromVsyncToPhotons_Float, 0.011f);
        vr::VRProperties()->SetBoolProperty(props, vr::Prop_IsOnDesktop_Bool, false);
        return vr::VRInitError_None;
    }

    void Deactivate() override { id_ = vr::k_unTrackedDeviceIndexInvalid; }
    void EnterStandby() override {}
    void* GetComponent(const char* name) override {
        if (strcmp(name, vr::IVRDisplayComponent_Version) == 0)
            return static_cast<vr::IVRDisplayComponent*>(this);
        return nullptr;
    }
    void DebugRequest(const char*, char* buf, uint32_t size) override { if (size > 0) buf[0] = 0; }
    vr::DriverPose_t GetPose() override { return MakePose(g_latest_pkt); }

    void Update(const VRPacket& pkt) {
        if (id_ == vr::k_unTrackedDeviceIndexInvalid) return;
        vr::DriverPose_t pose = MakePose(pkt);
        vr::VRServerDriverHost()->TrackedDevicePoseUpdated(id_, pose, sizeof(pose));
    }

    // Широкоформатный 16:9 экран (убирает квадратность и снижает нагрузку на видеокарту)
    void GetWindowBounds(int32_t* x, int32_t* y, uint32_t* w, uint32_t* h) override { *x = 0; *y = 0; *w = 960; *h = 540; }
    bool IsDisplayOnDesktop() override { return true; }
    bool IsDisplayRealDisplay() override { return false; }
    void GetRecommendedRenderTargetSize(uint32_t* w, uint32_t* h) override { *w = 960; *h = 540; }
    void GetEyeOutputViewport(vr::EVREye eye, uint32_t* x, uint32_t* y, uint32_t* w, uint32_t* h) override {
        *y = 0; *w = 480; *h = 540;
        *x = (eye == vr::Eye_Left) ? 0 : 480;
    }
    void GetProjectionRaw(vr::EVREye, float* l, float* r, float* t, float* b) override {
        *l = -1.35f; *r = 1.35f; *t = -0.76f; *b = 0.76f;
    }
    vr::DistortionCoordinates_t ComputeDistortion(vr::EVREye, float u, float v) override {
        return { {u, v}, {u, v}, {u, v} };
    }
    bool ComputeInverseDistortion(vr::HmdVector2_t* pResult, vr::EVREye, uint32_t, float fU, float fV) override {
        if (pResult) { pResult->v[0] = fU; pResult->v[1] = fV; }
        return true;
    }

private:
    static vr::DriverPose_t MakePose(const VRPacket& pkt) {
        vr::DriverPose_t p{};
        p.poseIsValid = true;
        p.result = vr::TrackingResult_Running_OK;
        p.deviceIsConnected = true;
        p.qWorldFromDriverRotation = { 1, 0, 0, 0 };
        p.qDriverFromHeadRotation = { 1, 0, 0, 0 };
        p.vecPosition[0] = pkt.head_pos[0];
        p.vecPosition[1] = pkt.head_pos[1];
        p.vecPosition[2] = pkt.head_pos[2];
        p.qRotation = { pkt.head_quat[0], pkt.head_quat[1], pkt.head_quat[2], pkt.head_quat[3] };
        return p;
    }
    uint32_t id_ = vr::k_unTrackedDeviceIndexInvalid;
};

class JJSControllerDriver : public vr::ITrackedDeviceServerDriver {
public:
    explicit JJSControllerDriver(vr::ETrackedControllerRole role) : role_(role) {}

    vr::EVRInitError Activate(uint32_t unObjectId) override {
        id_ = unObjectId;
        auto props = vr::VRProperties()->TrackedDeviceToPropertyContainer(id_);
        vr::VRProperties()->SetInt32Property(props, vr::Prop_ControllerRoleHint_Int32, role_);
        vr::VRProperties()->SetStringProperty(props, vr::Prop_ControllerType_String, "oculus_touch");
        vr::VRProperties()->SetStringProperty(props, vr::Prop_InputProfilePath_String, "{oculus}/input/touch_profile.json");
        vr::VRProperties()->SetStringProperty(props, vr::Prop_ManufacturerName_String, "Oculus");
        vr::VRProperties()->SetStringProperty(props, vr::Prop_ModelNumber_String,
            role_ == vr::TrackedControllerRole_LeftHand ? "Oculus Rift S (Left Controller)" : "Oculus Rift S (Right Controller)");

        auto in = vr::VRDriverInput();
        in->CreateScalarComponent(props, "/input/trigger/value", &h_trig_val_, vr::VRScalarType_Absolute, vr::VRScalarUnits_NormalizedOneSided);
        in->CreateBooleanComponent(props, "/input/trigger/click", &h_trig_clk_);
        in->CreateBooleanComponent(props, "/input/trigger/touch", &h_trig_tch_);

        in->CreateScalarComponent(props, "/input/grip/value", &h_grip_val_, vr::VRScalarType_Absolute, vr::VRScalarUnits_NormalizedOneSided);
        in->CreateBooleanComponent(props, "/input/grip/click", &h_grip_clk_);
        in->CreateBooleanComponent(props, "/input/grip/touch", &h_grip_tch_);

        in->CreateScalarComponent(props, "/input/joystick/x", &h_joy_x_, vr::VRScalarType_Absolute, vr::VRScalarUnits_NormalizedTwoSided);
        in->CreateScalarComponent(props, "/input/joystick/y", &h_joy_y_, vr::VRScalarType_Absolute, vr::VRScalarUnits_NormalizedTwoSided);
        in->CreateBooleanComponent(props, "/input/joystick/click", &h_joy_clk_);
        in->CreateBooleanComponent(props, "/input/joystick/touch", &h_joy_tch_);
        in->CreateBooleanComponent(props, "/input/system/click", &h_sys_clk_);

        if (role_ == vr::TrackedControllerRole_LeftHand) {
            in->CreateBooleanComponent(props, "/input/x/click", &h_prim_clk_);
            in->CreateBooleanComponent(props, "/input/x/touch", &h_prim_tch_);
            in->CreateBooleanComponent(props, "/input/y/click", &h_sec_clk_);
            in->CreateBooleanComponent(props, "/input/y/touch", &h_sec_tch_);
        } else {
            in->CreateBooleanComponent(props, "/input/a/click", &h_prim_clk_);
            in->CreateBooleanComponent(props, "/input/a/touch", &h_prim_tch_);
            in->CreateBooleanComponent(props, "/input/b/click", &h_sec_clk_);
            in->CreateBooleanComponent(props, "/input/b/touch", &h_sec_tch_);
        }
        return vr::VRInitError_None;
    }

    void Deactivate() override { id_ = vr::k_unTrackedDeviceIndexInvalid; }
    void EnterStandby() override {}
    void* GetComponent(const char*) override { return nullptr; }
    void DebugRequest(const char*, char* buf, uint32_t size) override { if (size > 0) buf[0] = 0; }
    vr::DriverPose_t GetPose() override { return last_pose_; }

    void Update(const VRHandPacket& hp) {
        if (id_ == vr::k_unTrackedDeviceIndexInvalid) return;

        last_pose_ = {};
        last_pose_.poseIsValid = (hp.tracked != 0);
        last_pose_.deviceIsConnected = true;
        last_pose_.result = hp.tracked ? vr::TrackingResult_Running_OK : vr::TrackingResult_Running_OutOfRange;
        last_pose_.qWorldFromDriverRotation = { 1, 0, 0, 0 };
        last_pose_.qDriverFromHeadRotation = { 1, 0, 0, 0 };
        last_pose_.vecPosition[0] = hp.pos[0];
        last_pose_.vecPosition[1] = hp.pos[1];
        last_pose_.vecPosition[2] = hp.pos[2];
        last_pose_.qRotation = { hp.quat[0], hp.quat[1], hp.quat[2], hp.quat[3] };
        vr::VRServerDriverHost()->TrackedDevicePoseUpdated(id_, last_pose_, sizeof(last_pose_));

        auto in = vr::VRDriverInput();
        in->UpdateScalarComponent(h_trig_val_, hp.trigger, 0);
        in->UpdateBooleanComponent(h_trig_clk_, hp.trigger > 0.65f, 0);
        in->UpdateBooleanComponent(h_trig_tch_, hp.trigger > 0.1f, 0);

        in->UpdateScalarComponent(h_grip_val_, hp.grip, 0);
        in->UpdateBooleanComponent(h_grip_clk_, hp.grip > 0.65f, 0);
        in->UpdateBooleanComponent(h_grip_tch_, hp.grip > 0.1f, 0);

        in->UpdateScalarComponent(h_joy_x_, hp.joy_x, 0);
        in->UpdateScalarComponent(h_joy_y_, hp.joy_y, 0);
        in->UpdateBooleanComponent(h_joy_clk_, hp.joy_click != 0, 0);
        in->UpdateBooleanComponent(h_joy_tch_, (hp.joy_x != 0 || hp.joy_y != 0), 0);

        in->UpdateBooleanComponent(h_prim_clk_, hp.btn_primary != 0, 0);
        in->UpdateBooleanComponent(h_prim_tch_, hp.btn_primary != 0, 0);
        in->UpdateBooleanComponent(h_sec_clk_, hp.btn_secondary != 0, 0);
        in->UpdateBooleanComponent(h_sec_tch_, hp.btn_secondary != 0, 0);
        in->UpdateBooleanComponent(h_sys_clk_, hp.btn_system != 0, 0);
    }

private:
    vr::ETrackedControllerRole role_;
    uint32_t id_ = vr::k_unTrackedDeviceIndexInvalid;
    vr::DriverPose_t last_pose_{};
    vr::VRInputComponentHandle_t h_trig_val_{}, h_trig_clk_{}, h_trig_tch_{};
    vr::VRInputComponentHandle_t h_grip_val_{}, h_grip_clk_{}, h_grip_tch_{};
    vr::VRInputComponentHandle_t h_joy_x_{}, h_joy_y_{}, h_joy_clk_{}, h_joy_tch_{};
    vr::VRInputComponentHandle_t h_prim_clk_{}, h_prim_tch_{}, h_sec_clk_{}, h_sec_tch_{}, h_sys_clk_{};
};

class JJSProvider : public vr::IServerTrackedDeviceProvider {
public:
    vr::EVRInitError Init(vr::IVRDriverContext* ctx) override {
        VR_INIT_SERVER_DRIVER_CONTEXT(ctx);
        hmd_ = new JJSHmdDriver();
        left_ = new JJSControllerDriver(vr::TrackedControllerRole_LeftHand);
        right_ = new JJSControllerDriver(vr::TrackedControllerRole_RightHand);
        vr::VRServerDriverHost()->TrackedDeviceAdded("JJSVR_HMD_001", vr::TrackedDeviceClass_HMD, hmd_);
        vr::VRServerDriverHost()->TrackedDeviceAdded("JJSVR_LEFT_001", vr::TrackedDeviceClass_Controller, left_);
        vr::VRServerDriverHost()->TrackedDeviceAdded("JJSVR_RIGHT_001", vr::TrackedDeviceClass_Controller, right_);
        running_ = true;
        net_thread_ = std::thread(&JJSProvider::UdpLoop, this);
        return vr::VRInitError_None;
    }

    void Cleanup() override {
        running_ = false;
        if (sock_ != INVALID_SOCKET) closesocket(sock_);
        if (net_thread_.joinable()) net_thread_.join();
        WSACleanup();
        delete hmd_; delete left_; delete right_;
        hmd_ = nullptr; left_ = nullptr; right_ = nullptr;
        VR_CLEANUP_SERVER_DRIVER_CONTEXT();
    }

    const char* const* GetInterfaceVersions() override { return vr::k_InterfaceVersions; }
    void RunFrame() override {
        VRPacket pkt;
        {
            std::lock_guard<std::mutex> lk(g_state_mtx);
            pkt = g_latest_pkt;
        }
        if (hmd_) hmd_->Update(pkt);
        if (left_) left_->Update(pkt.left);
        if (right_) right_->Update(pkt.right);
    }
    // Запрещаем SteamVR уходить в сон (убирает вылеты Roblox при простое)
    bool ShouldBlockStandbyMode() override { return true; }
    void EnterStandby() override {}
    void LeaveStandby() override {}

private:
    void UdpLoop() {
        WSADATA wsa;
        WSAStartup(MAKEWORD(2, 2), &wsa);
        sock_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(5555);
        addr.sin_addr.s_addr = htonl(INADDR_ANY);
        bind(sock_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr));

        VRPacket buf{};
        while (running_) {
            int n = recv(sock_, reinterpret_cast<char*>(&buf), sizeof(buf), 0);
            if (n == sizeof(VRPacket) && buf.magic == 0x4A4A5356) {
                std::lock_guard<std::mutex> lk(g_state_mtx);
                g_latest_pkt = buf;
            }
        }
    }

    JJSHmdDriver* hmd_ = nullptr;
    JJSControllerDriver* left_ = nullptr;
    JJSControllerDriver* right_ = nullptr;
    std::atomic<bool> running_{ false };
    std::thread net_thread_;
    SOCKET sock_ = INVALID_SOCKET;
};

static JJSProvider g_provider;

extern "C" __declspec(dllexport) void* HmdDriverFactory(const char* name, int* rc) {
    if (strcmp(vr::IServerTrackedDeviceProvider_Version, name) == 0) return &g_provider;
    if (rc) *rc = vr::VRInitError_Init_InterfaceNotFound;
    return nullptr;
}
