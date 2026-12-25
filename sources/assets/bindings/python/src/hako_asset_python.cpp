#include "Python.h"
#include <stdio.h>
#include "hako_asset.h"
#include "hako_asset_service.h"
#include "hako_conductor.h"
#include "hako_pro.hpp"
#include "hako_runtime_error_internal.hpp"

#include <exception>
#include <string>

#ifdef __cplusplus
extern "C" {
#endif

PyObject* py_on_initialize_callback = NULL;
PyObject* py_on_simulation_step_callback = NULL;
PyObject* py_on_manual_timing_control_callback = NULL;
PyObject* py_on_reset_callback = NULL;

static int callback_wrapper(PyObject* callback, hako_asset_context_t* context) {
    if (callback != NULL) {
        PyObject* context_capsule;
        if (context != NULL) {
            context_capsule = PyCapsule_New(context, NULL, NULL);
            if (!context_capsule) {
                PyErr_Print();
                return -1;
            }
        }
        else {
            context_capsule = Py_None;
        }

        PyObject* arglist = Py_BuildValue("(O)", context_capsule);
        Py_DECREF(context_capsule);

        if (!arglist) {
            PyErr_Print();
            return -1;
        }

        PyObject* result = PyObject_CallObject(callback, arglist);
        Py_DECREF(arglist);

        if (result == NULL) {
            PyErr_Print();
            return -1;
        }

        long c_result = PyLong_AsLong(result);
        Py_DECREF(result);

        if (PyErr_Occurred()) {
            PyErr_Print();
            return -1;
        }

        return (int)c_result;
    }
    return 0;
}

static int on_initialize_wrapper(hako_asset_context_t* context)
{
    return callback_wrapper(py_on_initialize_callback, context);
}
static int on_reset_wrapper(hako_asset_context_t* context)
{
    return callback_wrapper(py_on_reset_callback, context);
}
static int on_simulation_step_wrapper(hako_asset_context_t* context)
{
    return callback_wrapper(py_on_simulation_step_callback, context);
}
static int on_manual_timing_control_wrapper(hako_asset_context_t* context)
{
    return callback_wrapper(py_on_manual_timing_control_callback, context);
}

static struct hako_asset_callbacks_s hako_asset_callback_python;

static PyObject* raise_hakoniwa_runtime_error(const std::exception& error)
{
    PyErr_Format(PyExc_RuntimeError, "Hakoniwa runtime failure: %s", error.what());
    return NULL;
}

static PyObject* raise_unknown_hakoniwa_runtime_error()
{
    PyErr_SetString(PyExc_RuntimeError, "Hakoniwa runtime failure: unknown native exception");
    return NULL;
}

static PyObject* raise_hakoniwa_runtime_status(
    HakoRuntimeErrorStatus status,
    const char *message)
{
    if (status == HAKO_RUNTIME_ERROR_NONE) {
        return NULL;
    }
    const char *status_name = hako_runtime_error_status_name(status);
    std::string display = "Hakoniwa runtime failure: ";
    display += message != NULL && message[0] != '\0'
        ? message : "unknown native failure";
    PyObject *exception = PyObject_CallFunction(
        PyExc_RuntimeError, "s", display.c_str());
    if (exception == NULL) {
        return NULL;
    }
    PyObject *code = PyLong_FromLong(static_cast<long>(status));
    PyObject *name = PyUnicode_FromString(status_name);
    if (code == NULL || name == NULL ||
        PyObject_SetAttrString(exception, "hako_status_code", code) != 0 ||
        PyObject_SetAttrString(exception, "hako_status", name) != 0) {
        Py_XDECREF(code);
        Py_XDECREF(name);
        Py_DECREF(exception);
        return NULL;
    }
    Py_DECREF(code);
    Py_DECREF(name);
    PyErr_SetObject(PyExc_RuntimeError, exception);
    Py_DECREF(exception);
    return NULL;
}

static PyObject* raise_last_hakoniwa_runtime_error()
{
    return raise_hakoniwa_runtime_status(
        hako_runtime_last_error_status(), hako_runtime_last_error());
}

#define HAKO_PY_RAISE_IF_RUNTIME_ERROR() \
    do { \
        if (hako_runtime_last_error_status() != HAKO_RUNTIME_ERROR_NONE) { \
            return raise_last_hakoniwa_runtime_error(); \
        } \
    } while (false)

//asset_register
static PyObject* asset_register(PyObject*, PyObject* args) {
    const char *asset_name;
    const char *config_path;
    PyObject *callbacks_dict;
    long delta_usec;
    int model;

    if (!PyArg_ParseTuple(args, "ssOli", &asset_name, &config_path, &callbacks_dict, &delta_usec, &model)) {
        return NULL;
    }

    if (!PyDict_Check(callbacks_dict)) {
        PyErr_SetString(PyExc_TypeError, "callbacks must be a dictionary");
        return NULL;
    }
    py_on_initialize_callback = PyDict_GetItemString(callbacks_dict, "on_initialize");
    Py_XINCREF(py_on_initialize_callback);
    hako_asset_callback_python.on_initialize = on_initialize_wrapper;
    py_on_reset_callback = PyDict_GetItemString(callbacks_dict, "on_reset");
    Py_XINCREF(py_on_reset_callback);
    hako_asset_callback_python.on_reset = on_reset_wrapper;

    hako_asset_callback_python.on_simulation_step = on_simulation_step_wrapper;
    hako_asset_callback_python.on_manual_timing_control = on_manual_timing_control_wrapper;

    PyObject* temp;

    temp = PyDict_GetItemString(callbacks_dict, "on_simulation_step");
    if (temp == Py_None) {
        hako_asset_callback_python.on_simulation_step = NULL;
    } else if (temp != NULL) {
        Py_XINCREF(temp);
        Py_XDECREF(py_on_simulation_step_callback);
        py_on_simulation_step_callback = temp;
        hako_asset_callback_python.on_simulation_step = on_simulation_step_wrapper;
    }

    temp = PyDict_GetItemString(callbacks_dict, "on_manual_timing_control");
    if (temp == Py_None) {
        hako_asset_callback_python.on_manual_timing_control = NULL;
    } else if (temp != NULL) {
        Py_XINCREF(temp);
        Py_XDECREF(py_on_manual_timing_control_callback);
        py_on_manual_timing_control_callback = temp;
        hako_asset_callback_python.on_manual_timing_control = on_manual_timing_control_wrapper;
    }

    int result;
    try {
        result = hako_asset_register(
            asset_name,
            config_path,
            &hako_asset_callback_python,
            (hako_time_t)delta_usec,
            (HakoAssetModelType)model);
    }
    catch (const std::exception& error) {
        return raise_hakoniwa_runtime_error(error);
    }
    catch (...) {
        return raise_unknown_hakoniwa_runtime_error();
    }

    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        if (hako_asset_last_error()[0] != '\0') {
            return raise_last_hakoniwa_runtime_error();
        }
        Py_RETURN_FALSE;
    }
}
static volatile int interrupt_flag = 0;

static void set_interrupt_flag(int signum) {
    (void)signum;  // unused parameter
    interrupt_flag = 1;
    PyErr_SetInterrupt();
}

#ifdef _WIN32
#include <signal.h>
void setup_signal_handler(void) {
    signal(SIGINT, set_interrupt_flag);
}
#else
#include <signal.h>
void setup_signal_handler(void) {
    struct sigaction sa;
    sa.sa_handler = set_interrupt_flag;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sigaction(SIGINT, &sa, NULL);
}
#endif

static int is_force_stop(void) {
    if (interrupt_flag || PyErr_CheckSignals() != 0) {
        return -1;
    }
    return 0;
}

static PyObject* py_hako_asset_start(PyObject*, PyObject* args) {
    if (!PyArg_ParseTuple(args, "")) {
        return NULL;
    }

    int result = hako_asset_start_no_wait(is_force_stop);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}
static PyObject* py_hako_asset_simulation_time(PyObject*, PyObject*) {
    hako_time_t sim_time = hako_asset_simulation_time();
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    return PyLong_FromLongLong(sim_time);
}
static PyObject* py_hako_asset_simulation_state(PyObject*, PyObject*) {
    int state = hako_asset_simulation_state();
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    return PyLong_FromLong(state);
}
static PyObject* py_hako_asset_current_time(PyObject*, PyObject*) {
    hako_time_t current_time = hako_asset_current_time();
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    return PyLong_FromLongLong(current_time);
}
static PyObject* py_hako_asset_min_asset_time(PyObject*, PyObject*) {
    hako_time_t min_asset_time = hako_asset_min_asset_time();
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    return PyLong_FromLongLong(min_asset_time);
}
static PyObject* py_hako_asset_usleep(PyObject*, PyObject* args) {
    hako_time_t sleep_time_usec;

    if (!PyArg_ParseTuple(args, "L", &sleep_time_usec)) {
        return NULL;
    }

    int result = hako_asset_usleep_no_wait(sleep_time_usec, is_force_stop);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

static PyObject* py_hako_asset_pdu_read(PyObject*, PyObject* args) {
    const char* robo_name;
    HakoPduChannelIdType lchannel;
    Py_ssize_t buffer_len;

    if (!PyArg_ParseTuple(args, "siL", &robo_name, &lchannel, &buffer_len)) {
        return NULL;
    }

    char* buffer = (char*)malloc(buffer_len * sizeof(char));
    if (buffer == NULL) {
        PyErr_NoMemory();
        return NULL;
    }

    int result = hako_asset_pdu_read(robo_name, lchannel, buffer, (size_t)buffer_len);
    if (hako_runtime_last_error_status() != HAKO_RUNTIME_ERROR_NONE) {
        free(buffer);
        return raise_last_hakoniwa_runtime_error();
    }

    if (result != 0) {
        free(buffer);
        PyErr_Format(PyExc_RuntimeError, "hako_asset_pdu_read failed with error code: %d", result);
        return NULL;
    }

    PyObject* py_data = PyByteArray_FromStringAndSize(buffer, buffer_len);
    free(buffer);
    return py_data;
}

static PyObject* py_hako_asset_pdu_write(PyObject*, PyObject* args) {
    PyObject* py_pdu_data;
    char *robo_name;
    HakoPduChannelIdType lchannel;
    size_t len;
    if (!PyArg_ParseTuple(args, "siYL", &robo_name, &lchannel, &py_pdu_data, &len))
    {
        return NULL;
    }
    char* pdu_data = PyByteArray_AsString(py_pdu_data);
    int ret = hako_asset_pdu_write(robo_name, lchannel, pdu_data, len);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (ret == 0) {
        return Py_BuildValue("O", Py_True);
    }
    else {
        return Py_BuildValue("O", Py_False);
    }
}
static PyObject* py_hako_asset_pdu_create(PyObject*, PyObject* args) {
    const char* robo_name;
    HakoPduChannelIdType lchannel;
    size_t pdu_size;

    if (!PyArg_ParseTuple(args, "siL", &robo_name, &lchannel, &pdu_size)) {
        return NULL;
    }

    int result = hako_asset_pdu_create(robo_name, lchannel, pdu_size);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}
static PyObject* py_hako_conductor_start(PyObject*, PyObject* args) {
    hako_time_t delta_usec, max_delay_usec;

    if (!PyArg_ParseTuple(args, "LL", &delta_usec, &max_delay_usec)) {
        return NULL;
    }

    int result = hako_conductor_start(delta_usec, max_delay_usec);
    if (hako_conductor_last_error_status() != HAKO_RUNTIME_ERROR_NONE) {
        return raise_hakoniwa_runtime_status(
            hako_conductor_last_error_status(), hako_conductor_last_error());
    }
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

static PyObject* recv_event_callback_map = NULL;
static void on_data_recv_event_callback(int recv_event_id)
{
    if (recv_event_callback_map == NULL) {
        return;
    }

    PyObject* key = PyLong_FromLong(recv_event_id);
    PyObject* callback = PyDict_GetItem(recv_event_callback_map, key);
    Py_DECREF(key);

    if (callback && PyCallable_Check(callback)) {
        PyObject* args = Py_BuildValue("(i)", recv_event_id);
        PyObject* result = PyObject_CallObject(callback, args);
        Py_DECREF(args);
        if (!result) {
            PyErr_Print();
        } else {
            Py_DECREF(result);
        }
    }
}

static PyObject* py_hako_asset_register_data_recv_event(PyObject*, PyObject* args) {
    const char* robo_name;
    int lchannel;
    PyObject* callback;

    if (!PyArg_ParseTuple(args, "siO", &robo_name, &lchannel, &callback)) {
        return NULL;
    }
    //None check
    if (callback == Py_None) {
        // nothing to do
    }
    else if (!PyCallable_Check(callback)) {
        PyErr_SetString(PyExc_TypeError, "callback must be callable");
        return NULL;
    }
    int recv_event_id = -1;
    int result = -1;
    if (callback != Py_None) {
        result = hako_asset_register_data_recv_event(robo_name, lchannel, on_data_recv_event_callback, &recv_event_id);
    }
    else {
        result = hako_asset_register_data_recv_event(robo_name, lchannel, NULL, &recv_event_id);
    }
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result != 0) {
        PyErr_SetString(PyExc_RuntimeError, "hako_asset_register_data_recv_event failed");
        return NULL;
    }
    if (recv_event_callback_map == NULL) {
        recv_event_callback_map = PyDict_New();
    }
    if (callback != Py_None)
    {
        PyObject* key = PyLong_FromLong(recv_event_id);
        Py_XINCREF(callback);
        PyDict_SetItem(recv_event_callback_map, key, callback);
        Py_DECREF(key);
    }

    return PyLong_FromLong(recv_event_id);
}
static PyObject* py_hako_asset_check_data_recv_event(PyObject*, PyObject* args) {
    const char* robo_name;
    int lchannel;

    if (!PyArg_ParseTuple(args, "si", &robo_name, &lchannel)) {
        return NULL;
    }

    int result = hako_asset_check_data_recv_event(robo_name, lchannel);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

static PyObject* py_hako_asset_set_data_recv_event_pending(PyObject*, PyObject* args) {
    int recv_event_id;

    if (!PyArg_ParseTuple(args, "i", &recv_event_id)) {
        return NULL;
    }

    int result = hako_asset_set_data_recv_event_pending(recv_event_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

static PyObject* py_hako_asset_set_data_recv_event_resume(PyObject*, PyObject* args) {
    int recv_event_id;

    if (!PyArg_ParseTuple(args, "i", &recv_event_id)) {
        return NULL;
    }

    int result = hako_asset_set_data_recv_event_resume(recv_event_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

static PyObject* py_hako_conductor_stop(PyObject*, PyObject*) {
    hako_conductor_stop();
    if (hako_conductor_last_error_status() != HAKO_RUNTIME_ERROR_NONE) {
        return raise_hakoniwa_runtime_status(
            hako_conductor_last_error_status(), hako_conductor_last_error());
    }
    Py_RETURN_NONE;
}
static PyObject* py_init_for_external(PyObject*, PyObject*) {
    int result = hako_initialize_for_external();
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        if (hako_asset_last_error()[0] != '\0') {
            return raise_last_hakoniwa_runtime_error();
        }
        Py_RETURN_FALSE;
    }
}

static PyObject* py_hako_asset_service_initialize(PyObject*, PyObject* args) {
    const char* service_config_path;
    if (!PyArg_ParseTuple(args, "s", &service_config_path)) {
        return NULL;
    }
    int result = hako_asset_service_initialize(service_config_path);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

//#HAKO_API int hako_asset_service_server_create(const char* assetName, const char* serviceName);
static PyObject* py_hako_asset_service_server_create(PyObject*, PyObject* args) {
    PyObject* py_asset_name = NULL;
    const char* asset_name = NULL;
    const char* service_name = NULL;

    if (!PyArg_ParseTuple(args, "Os", &py_asset_name, &service_name)) {
        return NULL;
    }

    if (py_asset_name != Py_None) {
        if (!PyUnicode_Check(py_asset_name)) {
            PyErr_SetString(PyExc_TypeError, "asset_name must be a string or None");
            return NULL;
        }
        asset_name = PyUnicode_AsUTF8AndSize(py_asset_name, NULL);
        if (asset_name == NULL) {
            return NULL;
        }
    }

    int service_id = hako_asset_service_server_create(asset_name, service_name);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (service_id < 0) {
        Py_RETURN_NONE;
    }
    return PyLong_FromLong(service_id);
}


//#HAKO_API int hako_asset_service_server_poll(int service_id);
static PyObject* py_hako_asset_service_server_poll(PyObject*, PyObject* args) {
    int service_id;

    if (!PyArg_ParseTuple(args, "i", &service_id)) {
        return NULL;
    }

    int event = hako_asset_service_server_poll(service_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    return PyLong_FromLong(event);
}
//#HAKO_API int hako_asset_service_server_get_current_client_id(int service_id);
static PyObject* py_hako_asset_service_server_get_current_client_id(PyObject*, PyObject* args) {
    int service_id;

    if (!PyArg_ParseTuple(args, "i", &service_id)) {
        return NULL;
    }

    int result = hako_asset_service_server_get_current_client_id(service_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    return PyLong_FromLong(result);
}
//#HAKO_API int hako_asset_service_server_get_current_channel_id(int service_id, int* request_channel_id, int* response_channel_id);
static PyObject* py_hako_asset_service_server_get_current_channel_id(PyObject*, PyObject* args) {
    int service_id;
    int request_channel_id;
    int response_channel_id;

    if (!PyArg_ParseTuple(args, "i", &service_id)) {
        return NULL;
    }

    int result = hako_asset_service_server_get_current_channel_id(service_id, &request_channel_id, &response_channel_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        return Py_BuildValue("(ii)", request_channel_id, response_channel_id);
    } else {
        return NULL;
    }
}
//#HAKO_API int hako_asset_service_server_status(int service_id, int* status);
static PyObject* py_hako_asset_service_server_status(PyObject*, PyObject* args) {
    int service_id;
    int status;

    if (!PyArg_ParseTuple(args, "i", &service_id)) {
        return NULL;
    }

    int result = hako_asset_service_server_status(service_id, &status);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        return PyLong_FromLong(status);
    } else {
        return NULL;
    }
}
//#HAKO_API int hako_asset_service_server_get_request(int service_id, char** packet, size_t* packet_len);
static PyObject* py_hako_asset_service_server_get_request(PyObject*, PyObject* args) {
    int service_id;
    char* packet;
    size_t packet_len;

    if (!PyArg_ParseTuple(args, "i", &service_id)) {
        return NULL;
    }

    int result = hako_asset_service_server_get_request(service_id, &packet, &packet_len);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        PyObject* py_data = PyByteArray_FromStringAndSize(packet, packet_len);
        return py_data;
    } else {
        return NULL;
    }
}
//#HAKO_API int hako_asset_service_server_get_response_buffer(int service_id, char** packet, size_t* packet_len, int status, int result_code);
static PyObject* py_hako_asset_service_server_get_response_buffer(PyObject*, PyObject* args) {
    int service_id;
    int status;
    int result_code;
    char* packet = NULL;
    size_t packet_len = 0;

    // ← 引数3つ: service_id, status, result_code を受け取るように修正
    if (!PyArg_ParseTuple(args, "iii", &service_id, &status, &result_code)) {
        return NULL;
    }

    int result = hako_asset_service_server_get_response_buffer(
        service_id,
        &packet,
        &packet_len,
        status,
        result_code
    );
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    if (result == 0 && packet != NULL) {
        return PyByteArray_FromStringAndSize(packet, packet_len);
    } else {
        Py_RETURN_NONE;
    }
}

//#HAKO_API int hako_asset_service_server_put_response(int service_id, char* packet, size_t packet_len);
static PyObject* py_hako_asset_service_server_put_response(PyObject*, PyObject* args) {
    int service_id;
    PyObject* py_packet;

    if (!PyArg_ParseTuple(args, "iO!", &service_id, &PyByteArray_Type, &py_packet)) {
        return NULL;
    }

    char* packet = PyByteArray_AsString(py_packet);
    Py_ssize_t packet_len = PyByteArray_Size(py_packet);

    if (packet == NULL) {
        PyErr_SetString(PyExc_ValueError, "Invalid bytearray object for packet");
        return NULL;
    }

    int result = hako_asset_service_server_put_response(service_id, packet, (size_t)packet_len);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

//#HAKO_API int hako_asset_service_server_is_canceled(int service_id);
static PyObject* py_hako_asset_service_server_is_canceled(PyObject*, PyObject* args) {
    int service_id;

    if (!PyArg_ParseTuple(args, "i", &service_id)) {
        return NULL;
    }

    int result = hako_asset_service_server_is_canceled(service_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}
//#HAKO_API int hako_asset_service_server_set_progress(int service_id, int percentage);
static PyObject* py_hako_asset_service_server_set_progress(PyObject*, PyObject* args) {
    int service_id;
    int percentage;

    if (!PyArg_ParseTuple(args, "ii", &service_id, &percentage)) {
        return NULL;
    }

    int result = hako_asset_service_server_set_progress(service_id, percentage);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}
static PyObject* py_hako_asset_service_client_create(PyObject*, PyObject* args) {
    PyObject* py_asset_name;
    const char* asset_name = NULL;
    const char* service_name = NULL;
    const char* client_name = NULL;
    HakoServiceHandleType handle;

    if (!PyArg_ParseTuple(args, "Oss", &py_asset_name, &service_name, &client_name)) {
        return NULL;
    }

    // asset_name が None でなければ文字列へ変換
    if (py_asset_name != Py_None) {
        if (!PyUnicode_Check(py_asset_name)) {
            PyErr_SetString(PyExc_TypeError, "asset_name must be a string or None");
            return NULL;
        }
        asset_name = PyUnicode_AsUTF8AndSize(py_asset_name, NULL);
        if (asset_name == NULL) {
            return NULL;
        }
    }

    int result = hako_asset_service_client_create(asset_name, service_name, client_name, &handle);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result != 0) {
        Py_RETURN_NONE;
    }

    PyObject* py_dict = Py_BuildValue("{s:i, s:i}",
                                      "service_id", handle.service_id,
                                      "client_id", handle.client_id);
    return py_dict;
}

//#HAKO_API int hako_asset_service_client_poll(const HakoServiceHandleType* handle);
static PyObject* py_hako_asset_service_client_poll(PyObject*, PyObject* args) {
    PyObject* dict;
    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &dict)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "handle dict missing keys");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);

    int result = hako_asset_service_client_poll(&handle);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    // poll() の戻り値をそのまま Python の int に変換して返す
    return PyLong_FromLong(result);
}

static PyObject* py_hako_asset_service_client_get_channel_id(PyObject*, PyObject* args) {
    PyObject* dict;

    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &dict)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");

    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "handle dict missing keys 'service_id' or 'client_id'");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);
    int request_channel_id = 0;
    int response_channel_id = 0;

    int result = hako_asset_service_client_get_channel_id_by_handle(&handle, &request_channel_id, &response_channel_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        return Py_BuildValue("(ii)", request_channel_id, response_channel_id);
    } else {
        Py_RETURN_NONE;
    }
}



//#HAKO_API int hako_asset_service_client_get_request_buffer(const HakoServiceHandleType* handle, char** packet, size_t* packet_len, int opcode, int poll_interval_msec);
static PyObject* py_hako_asset_service_client_get_request_buffer(PyObject*, PyObject* args) {
    PyObject* dict;
    int opcode, poll_interval_msec;

    if (!PyArg_ParseTuple(args, "O!ii", &PyDict_Type, &dict, &opcode, &poll_interval_msec)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "Missing 'service_id' or 'client_id' in handle dict");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);

    char* packet = NULL;
    size_t packet_len = 0;

    int result = hako_asset_service_client_get_request_buffer(
        &handle,
        &packet,
        &packet_len,
        opcode,
        poll_interval_msec
    );
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();

    if (result == 0 && packet != NULL) {
        return PyByteArray_FromStringAndSize(packet, packet_len);
    }

    Py_RETURN_NONE;
}


//#HAKO_API int hako_asset_service_client_call_request(const HakoServiceHandleType* handle, char* packet, size_t packet_len, int timeout_msec);
static PyObject* py_hako_asset_service_client_call_request(PyObject*, PyObject* args) {
    PyObject* dict;
    PyObject* py_packet;
    int timeout_msec;

    if (!PyArg_ParseTuple(args, "O!Oi", &PyDict_Type, &dict, &py_packet, &timeout_msec)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "Missing 'service_id' or 'client_id' in handle dict");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);

    char* packet = PyByteArray_AsString(py_packet);
    Py_ssize_t packet_len = PyByteArray_Size(py_packet);
    if (packet == NULL || packet_len <= 0) {
        PyErr_SetString(PyExc_ValueError, "Invalid packet data");
        return NULL;
    }

    int result = hako_asset_service_client_call_request(&handle, packet, (size_t)packet_len, timeout_msec);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    }
    Py_RETURN_FALSE;
}


//#HAKO_API int hako_asset_service_client_get_response(const HakoServiceHandleType* handle, char** packet, size_t* packet_len, int timeout);
static PyObject* py_hako_asset_service_client_get_response(PyObject*, PyObject* args) {
    PyObject* dict;
    int timeout;

    if (!PyArg_ParseTuple(args, "O!i", &PyDict_Type, &dict, &timeout)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "Missing 'service_id' or 'client_id' in handle dict");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);
    //std::cout << "service_id: " << handle.service_id << ", client_id: " << handle.client_id << std::endl;
    char* packet = NULL;
    size_t packet_len = 0;

    int result = hako_asset_service_client_get_response(&handle, &packet, &packet_len, timeout);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    //std::cout << "result: " << result << std::endl;
    if (result == 0 && packet != NULL) {
        return PyByteArray_FromStringAndSize(packet, packet_len);
    }

    Py_RETURN_NONE;
}

//#HAKO_API int hako_asset_service_client_cancel_request(const HakoServiceHandleType* handle);
static PyObject* py_hako_asset_service_client_cancel_request(PyObject*, PyObject* args) {
    PyObject* dict;

    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &dict)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "Missing 'service_id' or 'client_id' in handle dict");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);

    int result = hako_asset_service_client_cancel_request(&handle);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}

//#HAKO_API int hako_asset_service_client_get_progress(const HakoServiceHandleType* handle);
static PyObject* py_hako_asset_service_client_get_progress(PyObject*, PyObject* args) {
    PyObject* dict;

    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &dict)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "Missing 'service_id' or 'client_id' in handle dict");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);

    int progress = hako_asset_service_client_get_progress(&handle);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    return PyLong_FromLong(progress);
}

//#HAKO_API int hako_asset_service_client_status(const HakoServiceHandleType* handle, int* status);
static PyObject* py_hako_asset_service_client_status(PyObject*, PyObject* args) {
    PyObject* dict;

    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &dict)) {
        return NULL;
    }

    PyObject* py_service_id = PyDict_GetItemString(dict, "service_id");
    PyObject* py_client_id = PyDict_GetItemString(dict, "client_id");
    if (!py_service_id || !py_client_id) {
        PyErr_SetString(PyExc_KeyError, "Missing 'service_id' or 'client_id' in handle dict");
        return NULL;
    }

    HakoServiceHandleType handle;
    handle.service_id = (int)PyLong_AsLong(py_service_id);
    handle.client_id = (int)PyLong_AsLong(py_client_id);

    int status = 0;
    int result = hako_asset_service_client_status(&handle, &status);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        return PyLong_FromLong(status);
    }
    Py_RETURN_NONE;
}

static PyObject* py_hako_asset_service_get_channel_id(PyObject*, PyObject* args) 
{
    int service_id;
    int client_id;

    if (!PyArg_ParseTuple(args, "ii", &service_id, &client_id)) {
        return NULL;
    }

    hako_runtime_clear_error();
    try {
        auto pro_data = hako::data::pro::hako_pro_get_data();
        if (pro_data == nullptr) {
            PyErr_SetString(PyExc_RuntimeError, "Failed to get pro data");
            return NULL;
        }
        auto& service_entry = pro_data->get_service_entry(service_id);
        int req_id = service_entry.clientChannelMap[client_id].requestChannelId;
        int res_id = service_entry.clientChannelMap[client_id].responseChannelId;

        if (req_id < 0 || res_id < 0) {
            Py_RETURN_NONE;
        }

        return Py_BuildValue("(ii)", req_id, res_id);
    }
    catch (...) {
        hako::runtime::error::capture_current_exception();
        return raise_last_hakoniwa_runtime_error();
    }
}
static PyObject* py_hako_trigger_event(PyObject*, PyObject* args) {
    int event_id;
    if (!PyArg_ParseTuple(args, "i", &event_id)) {
        return NULL;
    }

    int result = hako_trigger_event(event_id);
    HAKO_PY_RAISE_IF_RUNTIME_ERROR();
    if (result == 0) {
        Py_RETURN_TRUE;
    } else {
        Py_RETURN_FALSE;
    }
}


static PyMethodDef hako_asset_python_methods[] = {
    {"asset_register", asset_register, METH_VARARGS, "Register asset"},
    {"init_for_external", py_init_for_external, METH_NOARGS, "Initialize for external"},
    {"pdu_create", py_hako_asset_pdu_create, METH_VARARGS, "Create PDU data for the specified robot name and channel ID."},
    {"start", py_hako_asset_start, METH_VARARGS, "Start the asset."},
    {"simulation_time", py_hako_asset_simulation_time, METH_NOARGS, "Get the current simulation time."},
    {"simulation_state", py_hako_asset_simulation_state, METH_NOARGS, "Get the current simulation state (HAKO_ASSET_SIM_STATE_*), or -1 before the asset is registered."},
    {"asset_current_time", py_hako_asset_current_time, METH_NOARGS, "Get the current asset time."},
    {"min_asset_time", py_hako_asset_min_asset_time, METH_NOARGS, "Get the minimum simulation time reported by registered assets."},
    {"usleep", py_hako_asset_usleep, METH_VARARGS, "Sleep for the specified time in microseconds."},
    {"pdu_read", py_hako_asset_pdu_read, METH_VARARGS, "Read PDU data for the specified robot name and channel ID."},
    {"pdu_write", py_hako_asset_pdu_write, METH_VARARGS, "Write PDU data for the specified robot name and channel ID."},
    {"register_data_recv_event", py_hako_asset_register_data_recv_event, METH_VARARGS, "Register data receive event callback."},
    {"check_data_recv_event", py_hako_asset_check_data_recv_event, METH_VARARGS, "Check if data was received for a given channel (flag-based)."},
    {"set_data_recv_event_pending", py_hako_asset_set_data_recv_event_pending, METH_VARARGS, "Set data receive event to pending mode."},
    {"set_data_recv_event_resume", py_hako_asset_set_data_recv_event_resume, METH_VARARGS, "Resume data receive event notifications."},
    {"conductor_start", py_hako_conductor_start, METH_VARARGS, "Start the conductor with specified delta and max delay usec."},
    {"conductor_stop", py_hako_conductor_stop, METH_NOARGS, "Stop the conductor."},
    {"service_initialize", py_hako_asset_service_initialize, METH_VARARGS, "Initialize asset service."},
    //#HAKO_API int hako_asset_service_server_create(const char* assetName, const char* serviceName);
    {"asset_service_create", py_hako_asset_service_server_create, METH_VARARGS, "Initialize asset service."},
    //#HAKO_API int hako_asset_service_server_poll(int service_id);
    {"asset_service_server_poll", py_hako_asset_service_server_poll, METH_VARARGS, "Poll asset service."},
    //#HAKO_API int hako_asset_service_server_get_current_client_id(int service_id);
    {"asset_service_server_get_current_client_id", py_hako_asset_service_server_get_current_client_id, METH_VARARGS, "Get current client ID."},
    //#HAKO_API int hako_asset_service_server_get_current_channel_id(int service_id, int* request_channel_id, int* response_channel_id);
    {"asset_service_server_get_current_channel_id", py_hako_asset_service_server_get_current_channel_id, METH_VARARGS, "Get current channel ID."},
    //#HAKO_API int hako_asset_service_server_status(int service_id, int* status);
    {"asset_service_server_status", py_hako_asset_service_server_status, METH_VARARGS, "Get server status."},
    //#HAKO_API int hako_asset_service_server_get_request(int service_id, char** packet, size_t* packet_len);
    {"asset_service_server_get_request", py_hako_asset_service_server_get_request, METH_VARARGS, "Get request data."},
    //#HAKO_API int hako_asset_service_server_get_response_buffer(int service_id, char** packet, size_t* packet_len, int status, int result_code);
    {"asset_service_server_get_response_buffer", py_hako_asset_service_server_get_response_buffer, METH_VARARGS, "Get response buffer."},
    //#HAKO_API int hako_asset_service_server_put_response(int service_id, char* packet, size_t packet_len);
    {"asset_service_server_put_response", py_hako_asset_service_server_put_response, METH_VARARGS, "Put response data."},
    //#HAKO_API int hako_asset_service_server_is_canceled(int service_id);
    {"asset_service_server_is_canceled", py_hako_asset_service_server_is_canceled, METH_VARARGS, "Check if service is canceled."},
    //#HAKO_API int hako_asset_service_server_set_progress(int service_id, int percentage);
    {"asset_service_server_set_progress", py_hako_asset_service_server_set_progress, METH_VARARGS, "Set progress."},
    //#HAKO_API int hako_asset_service_client_create(const char* assetName, const char* serviceName, const char* clientName, HakoServiceHandleType* handle);
    {"asset_service_client_create", py_hako_asset_service_client_create, METH_VARARGS, "Create asset service client."},
    //#HAKO_API int hako_asset_service_client_poll(const HakoServiceHandleType* handle);
    {"asset_service_client_poll", py_hako_asset_service_client_poll, METH_VARARGS, "Poll asset service client."},
    //#HAKO_API int hako_asset_service_client_get_current_channel_id(int service_id, int* request_channel_id, int* response_channel_id);
    {"asset_service_client_get_channel_id", py_hako_asset_service_client_get_channel_id, METH_VARARGS, "Get current channel ID."},
    //#HAKO_API int hako_asset_service_client_get_request_buffer(const HakoServiceHandleType* handle, char** packet, size_t* packet_len, int opcode, int poll_interval_msec);
    {"asset_service_client_get_request_buffer", py_hako_asset_service_client_get_request_buffer, METH_VARARGS, "Get request buffer."},
    //#HAKO_API int hako_asset_service_client_call_request(const HakoServiceHandleType* handle, char* packet, size_t packet_len, int timeout_msec);
    {"asset_service_client_call_request", py_hako_asset_service_client_call_request, METH_VARARGS, "Call request."},
    //#HAKO_API int hako_asset_service_client_get_response(const HakoServiceHandleType* handle, char** packet, size_t* packet_len, int timeout);
    {"asset_service_client_get_response", py_hako_asset_service_client_get_response, METH_VARARGS, "Get response."},
    //#HAKO_API int hako_asset_service_client_cancel_request(const HakoServiceHandleType* handle);
    {"asset_service_client_cancel_request", py_hako_asset_service_client_cancel_request, METH_VARARGS, "Cancel request."},
    //#HAKO_API int hako_asset_service_client_get_progress(const HakoServiceHandleType* handle);
    {"asset_service_client_get_progress", py_hako_asset_service_client_get_progress, METH_VARARGS, "Get progress."},
    //#HAKO_API int hako_asset_service_client_status(const HakoServiceHandleType* handle, int* status);
    {"asset_service_client_status", py_hako_asset_service_client_status, METH_VARARGS, "Get client status."},
    {"asset_service_get_channel_id", py_hako_asset_service_get_channel_id, METH_VARARGS, "Get channel ID."},
    {"trigger_event", py_hako_trigger_event, METH_VARARGS, "Trigger event."},
    { NULL,  NULL,  0, NULL},
};
//module creator
PyMODINIT_FUNC PyInit_hakopy(void)
{
    int python_major = 0;
    int python_minor = 0;
    if (sscanf(Py_GetVersion(), "%d.%d", &python_major, &python_minor) != 2) {
        PyErr_SetString(PyExc_ImportError,
            "hakopy could not determine the running Python version");
        return NULL;
    }
    if (python_major < 3 || (python_major == 3 && python_minor < 12)) {
        PyErr_SetString(PyExc_ImportError,
            "hakopy requires Python 3.12 or later");
        return NULL;
    }

    setup_signal_handler();
    static struct PyModuleDef hako_obj;
    hako_obj.m_base = PyModuleDef_HEAD_INIT;
    hako_obj.m_name = "hako_asset_python";
    hako_obj.m_doc = "Python3 C API Module(Hakoniwa)";
    hako_obj.m_methods = hako_asset_python_methods;
    hako_obj.m_slots = NULL;
    PyObject* m = PyModule_Create(&hako_obj);
    if (m == NULL)
        return NULL;

    PyModule_AddIntConstant(m, "HAKO_ASSET_MODEL_PLANT", HAKO_ASSET_MODEL_PLANT);
    PyModule_AddIntConstant(m, "HAKO_ASSET_MODEL_CONTROLLER", HAKO_ASSET_MODEL_CONTROLLER);

    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_STOPPED", HAKO_ASSET_SIM_STATE_STOPPED);
    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_RUNNABLE", HAKO_ASSET_SIM_STATE_RUNNABLE);
    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_RUNNING", HAKO_ASSET_SIM_STATE_RUNNING);
    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_STOPPING", HAKO_ASSET_SIM_STATE_STOPPING);
    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_RESETTING", HAKO_ASSET_SIM_STATE_RESETTING);
    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_ERROR", HAKO_ASSET_SIM_STATE_ERROR);
    PyModule_AddIntConstant(m, "HAKO_ASSET_SIM_STATE_TERMINATED", HAKO_ASSET_SIM_STATE_TERMINATED);

    PyModule_AddIntConstant(m, "HAKO_SERVICE_SERVER_API_EVENT_NONE", HAKO_SERVICE_SERVER_API_EVENT_NONE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_SERVER_API_EVENT_REQUEST_IN", HAKO_SERVICE_SERVER_API_REQUEST_IN);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_SERVER_API_EVENT_CANCEL", HAKO_SERVICE_SERVER_API_REQUEST_CANCEL);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_SERVER_API_STATUS_IDLE", HAKO_SERVICE_SERVER_API_STATUS_IDLE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_SERVER_API_STATUS_DOING", HAKO_SERVICE_SERVER_API_STATUS_DOING);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_SERVER_API_STATUS_CANCELING", HAKO_SERVICE_SERVER_API_STATUS_CANCELING);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_EVENT_NONE", HAKO_SERVICE_CLIENT_API_EVENT_NONE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_EVENT_RESPONSE_IN", HAKO_SERVICE_CLIENT_API_RESPONSE_IN);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_EVENT_REQUEST_TIMEOUT", HAKO_SERVICE_CLIENT_API_REQUEST_TIMEOUT);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_EVENT_REQUEST_CANCEL_DONE", HAKO_SERVICE_CLIENT_API_REQUEST_CANCEL_DONE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_STATE_IDLE", HAKO_SERVICE_CLIENT_API_STATE_IDLE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_STATE_DOING", HAKO_SERVICE_CLIENT_API_STATE_DOING);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_STATE_CANCELING", HAKO_SERVICE_CLIENT_API_STATE_CANCELING);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_RESULT_CODE_OK", HAKO_SERVICE_API_RESULT_CODE_OK);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_RESULT_CODE_ERROR", HAKO_SERVICE_API_RESULT_CODE_ERROR);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_RESULT_CODE_CANCELED", HAKO_SERVICE_API_RESULT_CODE_CANCELED);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_RESULT_CODE_INVALID", HAKO_SERVICE_API_RESULT_CODE_INVALID);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_RESULT_CODE_BUSY", HAKO_SERVICE_API_RESULT_CODE_BUSY);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_STATUS_NONE", HAKO_SERVICE_API_STATUS_NONE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_STATUS_DOING", HAKO_SERVICE_API_STATUS_DOING);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_STATUS_CANCELING", HAKO_SERVICE_API_STATUS_CANCELING);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_STATUS_DONE", HAKO_SERVICE_API_STATUS_DONE);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_API_STATUS_ERROR", HAKO_SERVICE_API_STATUS_ERROR);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_OPCODE_REQUEST", HAKO_SERVICE_CLIENT_API_OPCODE_REQUEST);
    PyModule_AddIntConstant(m, "HAKO_SERVICE_CLIENT_API_OPCODE_CANCEL", HAKO_SERVICE_CLIENT_API_OPCODE_CANCEL);
    PyModule_AddIntConstant(m, "HAKO_TRIGGER_EVENT_ID_START", HAKO_TRIGGER_EVENT_ID_START);
    PyModule_AddIntConstant(m, "HAKO_TRIGGER_EVENT_ID_STOP", HAKO_TRIGGER_EVENT_ID_STOP);
    PyModule_AddIntConstant(m, "HAKO_TRIGGER_EVENT_ID_RESET", HAKO_TRIGGER_EVENT_ID_RESET);

    return m;
}
#ifdef __cplusplus
}
#endif
